# ============================================================
# routes/api.py — API scientifica: composti, abbinamenti, strumenti, STT, vision.
# Dipende da: db, ai, contenuto, utils.
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
from flask import Blueprint, request, jsonify
from db import carica_grafo, _dati, _get_conn, _release_conn
from ai import estrai_entita, cerca_contesto, _haiku_raw

# ── CID PubChem verificati (data/composti_cid.json) ──────────────────────────
# Mappa composto->CID risolta e verificata su PubChem (name->CID). I pubchem_cid
# nel grafo erano inaffidabili (puntavano a molecole sbagliate, es. 1-octen-3-olo
# -> un macrociclo): i link furono rimossi (#360). Qui li riabilitiamo in modo
# onesto collegando SOLO i CID con stato "risolto" (n_match==1): un nome ambiguo
# o non risolto resta senza link. Un link errato tradisce la fiducia sul dato.
_CID_VERIF = {}
try:
    import os as _os_cid, json as _json_cid
    _cid_path = _os_cid.path.join(_os_cid.path.dirname(__file__), "..", "data", "composti_cid.json")
    with open(_cid_path, encoding="utf-8") as _f_cid:
        _cid_raw = _json_cid.load(_f_cid)
    for _nm, _r in (_cid_raw.get("composti") or {}).items():
        if _r.get("stato") == "risolto" and _r.get("cid"):
            _CID_VERIF[_nm.strip().lower()] = _r["cid"]
except Exception:
    _CID_VERIF = {}


# ── Fase 1 flavor network: filtro di presentazione dei nomi sporchi ──────────
# Il dataset Ahn ha nomi da laboratorio ("Petitgrain Lemon", "Aroma Di Limone
# Naturale"). Questo NON è la bonifica completa (entity resolution) — è un filtro
# leggero che, al momento di MOSTRARE un abbinamento, normalizza o scarta i nomi
# palesemente tecnici, così l'utente non vede "roba da database".
_NOMI_SPORCHI_MAP = {
    "petitgrain lemon": "limone", "aroma di limone naturale": "limone",
    "lemon peel": "limone", "lemon juice": "limone", "succo di limone": "limone",
    "lime juice": "lime", "mozzarella di bufala": "mozzarella",
    "mozzarella di giornata": "mozzarella", "basilico genovese": "basilico",
    "muscat grape": "uva", "uva concord": "uva",
}
# marcatori che indicano un nome tecnico da scartare se non mappato
_MARCATORI_SPORCHI = ("aroma di", "aroma naturale", "natural flavor", "extract",
                      "estratto di", "oleoresin", "distillate", "concentrate")

# ── Fase 2: famiglie per ridurre la ridondanza (non 4 agrumi di fila) ────────
# Mappa ingrediente → famiglia. Limitiamo a max 2 elementi per famiglia e
# scartiamo il nome-categoria generico ("agrumi") se ci sono già ingredienti
# specifici di quella famiglia.
_FAMIGLIA = {
    "limone":"agrumi","lime":"agrumi","arancia":"agrumi","mandarino":"agrumi",
    "pompelmo":"agrumi","bergamotto":"agrumi","cedro":"agrumi","clementina":"agrumi",
    "tè nero":"tè","tè verde":"tè","tè bianco":"tè","matcha":"tè",
    "lampone":"frutti_rossi","mora":"frutti_rossi","mirtillo":"frutti_rossi",
    "fragola":"frutti_rossi","ribes":"frutti_rossi",
    "basilico":"erbe","menta":"erbe","rosmarino":"erbe","timo":"erbe",
    "prezzemolo":"erbe","salvia":"erbe","origano":"erbe",
    # LATTICINI (il buco del parmigiano->formaggi): la famiglia non c'era, per questo non filtrava
    "parmigiano":"latticini","parmigiano reggiano":"latticini","pecorino":"latticini","pecorino romano":"latticini",
    "mozzarella":"latticini","grana":"latticini","gruyère":"latticini","gruyere":"latticini","provolone":"latticini",
    "caciocavallo":"latticini","fontina":"latticini","gorgonzola":"latticini","ricotta":"latticini","asiago":"latticini",
    "emmental":"latticini","cheddar":"latticini","formaggio cheddar":"latticini","brie":"latticini","taleggio":"latticini",
    "scamorza":"latticini","camembert":"latticini","feta":"latticini","formaggio":"latticini","caprino":"latticini",
    "burrata":"latticini","mascarpone":"latticini","robiola":"latticini","formaggio erborinato":"latticini",
    "formaggio cremoso":"latticini","formaggio capra":"latticini","stracchino":"latticini","roquefort":"latticini",
    "burro":"latticini","panna":"latticini","latte":"latticini","yogurt":"latticini",
    # CARNE
    "manzo":"carne","vitello":"carne","maiale":"carne","agnello":"carne","pollo":"carne","tacchino":"carne",
    "anatra":"carne","coniglio":"carne","pancetta":"carne","salsiccia":"carne","prosciutto":"carne","guanciale":"carne",
    # DISTILLATI
    "gin":"distillati","vodka":"distillati","rum":"distillati","whisky":"distillati","whiskey":"distillati",
    "tequila":"distillati","brandy":"distillati","cognac":"distillati","grappa":"distillati","bourbon":"distillati","mezcal":"distillati",
}
# nomi-categoria generici da scartare quando c'è già un ingrediente specifico
_CATEGORIE_GENERICHE = {"agrumi", "erbe", "frutti rossi", "frutti di bosco",
                        "spezie", "tè", "frutta", "verdura", "latticini"}

def _nome_pulito(nome):
    """Restituisce (nome_pulito, tienilo). tienilo=False → scarta dall'output."""
    if not nome:
        return (nome, False)
    n = nome.strip().lower()
    # 1) mappa esplicita
    if n in _NOMI_SPORCHI_MAP:
        return (_NOMI_SPORCHI_MAP[n], True)
    # 2) contiene marcatori tecnici → scarta (non sappiamo pulirlo bene)
    for m in _MARCATORI_SPORCHI:
        if m in n:
            return (nome, False)
    # 3) nome con troppe maiuscole interne (es. "Carne Cruda Di Manzo", "Manzo Arrosto"):
    #    normalizzo in minuscolo pulito (title-case inglese → italiano leggibile)
    parole = nome.strip().split()
    if len(parole) >= 2 and sum(1 for p in parole if p[:1].isupper()) >= 2:
        # metto tutto minuscolo, poi maiuscola solo sulla prima parola
        pulito = " ".join(parole).lower()
        pulito = pulito[:1].upper() + pulito[1:] if pulito else pulito
        return (pulito, True)
    return (nome.strip(), True)

def _pulisci_abbinamenti(lista, campo="ingrediente", max_famiglia=3, ingrediente_base=None):
    """Filtra una lista di abbinamenti: normalizza nomi, scarta gli sporchi,
    deduplica per nome pulito, e limita la ridondanza di famiglia (max 2 agrumi,
    ecc.) scartando anche le categorie generiche. Mantiene l'ordine.
    Se ingrediente_base è passato, scarta i partner che sono varianti dello stesso
    ingrediente (maiale -> Maiale Arrosto, Pancetta): abbinare X con X non è utile."""
    visti = set()
    fam_count = {}
    out = []
    # radice dell'ingrediente base per scartare le auto-varianti (maiale->maiale arrosto)
    base_radice = None
    if ingrediente_base:
        base_radice = ingrediente_base.strip().lower()[:5]
        # famiglia del base: scarto anche i partner della stessa famiglia-carne se base è carne
    # prima passata: quali famiglie hanno ingredienti specifici?
    fam_presenti = set()
    for a in lista:
        nome = (a.get(campo) or a.get("nome") or a.get("a") or "") if isinstance(a, dict) else str(a)
        fam = _FAMIGLIA.get(nome.strip().lower())
        if fam:
            fam_presenti.add(fam)
    for a in lista:
        if isinstance(a, dict):
            nome = a.get(campo) or a.get("nome") or a.get("a") or ""
        else:
            nome = str(a)
        pulito, tieni = _nome_pulito(nome)
        if not tieni:
            continue
        chiave = pulito.lower()
        if chiave in visti:
            continue
        # scarta le auto-varianti: partner che condivide la radice col base
        if base_radice and len(base_radice) >= 4 and base_radice in chiave:
            continue
        # scarta la categoria generica se c'è già un ingrediente specifico
        if chiave in _CATEGORIE_GENERICHE:
            continue
        # limita la ridondanza di famiglia
        fam = _FAMIGLIA.get(chiave)
        if fam:
            if fam_count.get(fam, 0) >= max_famiglia:
                continue
            fam_count[fam] = fam_count.get(fam, 0) + 1
        visti.add(chiave)
        if isinstance(a, dict):
            a2 = dict(a)
            if campo in a2: a2[campo] = pulito
            elif "nome" in a2: a2["nome"] = pulito
            elif "a" in a2: a2["a"] = pulito
            out.append(a2)
        else:
            out.append(pulito)
    # SCORE DI SPECIFICITÀ (Sprint 3): declasso gli ingredienti-hub (manzo, carne...) che per
    # composti ubiquitari si abbinano a QUALSIASI cosa. Non li elimino (a volte sono validi), ma
    # li spingo in fondo così emergono gli abbinamenti caratteristici. Salta se il base è un hub.
    base_l = (ingrediente_base or "").strip().lower()
    if base_l not in _INGREDIENTI_HUB:
        def _e_hub(item):
            nm = (item.get(campo) or item.get("nome") or item.get("a") or "") if isinstance(item, dict) else str(item)
            return 1 if nm.strip().lower() in _INGREDIENTI_HUB else 0
        out.sort(key=_e_hub)  # gli hub (1) vanno in fondo, stabile
    return out


# ingredienti che dominano gli abbinamenti per composti generici (rumore di fondo):
# vanno declassati per far emergere gli abbinamenti caratteristici (score di specificità)
_INGREDIENTI_HUB = {
    "manzo", "manzo arrosto", "carne cruda di manzo", "carne di manzo", "maiale arrosto",
    "maiale stagionato", "carne", "brodo di carne", "carne cotta", "fegato",
}
from contenuto import _scheda_lang, _numero_bersaglio
from utils import _profilo_default, _aggiorna_profilo, _check_rate_limit, _check_rate_limit_ai, _chiave_rate, _ai_giu_response, device_id_valido
from auth import _utente_da_token
from config import DATABASE_URL
import os, json, re
import ai_gateway as GW
bp = Blueprint("api", __name__)


# stati di provenienza che indicano una STIMA (non una misura/citazione verificata):
# un nodo con questo stato non può valere "A" (Dato molecolare verificato).
_STATI_STIMA = {"stimato_ai", "stimato"}


def _classifica_evidence(data, ev_level):
    """Classificatore evidence A/B/C — puro e testabile senza Flask/DB.

    - ``ev_level``: livello già rilevato a monte (request.environ) o None.
    - Onestà dei dati: un nodo la cui provenienza è una stima
      (``data['provenienza']['stato']`` in _STATI_STIMA, es. 'stimato_AI')
      NON può essere 'A' ("Dato molecolare verificato"), anche quando manca una
      ``fonte`` top-level. In quel caso scende a 'C' ("Suggerimento AI non
      verificato"), il tier più basso già previsto dal contratto.
    - Per tutti gli altri casi il comportamento resta identico a prima.
    """
    d = data if isinstance(data, dict) else {}
    _fonte = str(d.get("fonte", "")).lower()
    _stato_prov = str((d.get("provenienza") or {}).get("stato", "")).lower()
    _e_stima = _stato_prov in _STATI_STIMA
    if ev_level is None:
        if _e_stima:
            return "C"
        return "C" if ("ai" in _fonte or "matter lab ai" in _fonte) else "A"
    # livello già rilevato: ma una stima non può spacciarsi per verificata
    if _e_stima and ev_level == "A":
        return "C"
    return ev_level


# parole vuote (non discriminano il sintomo): evitano che "troppo"/"poco" matchino tutto il patrimonio
_STOP_SINTOMO = {
    "troppo","troppa","troppi","troppe","poco","poca","pochi","poche","molto","molta","molti","molte",
    "tanto","tanta","tanti","tante","meno","piu","più","quando","come","dove","perche","perché",
    "della","dello","delle","degli","dell","questa","questo","questi","queste","essere","viene","vengono",
    "fare","cosa","senza","sempre","dopo","prima","bene","male","tutto","tutta","nella","nello","negli",
    "con","per","che","non","una","uno","gli","delle","mio","mia","miei","sono","resta","risulta","viene"
}

# parole GENERICHE di difetto/processo: compaiono in quasi ogni sintomo di cucina
# (duro, cotto, temperatura, tempo...). Da sole NON ancorano un match col patrimonio:
# altrimenti una domanda sui CARCIOFI tira ipotesi da gnocchi/tortellini/pad thai solo
# perche' condividono "duri"/"cotti". La rilevanza deve reggersi su una parola SPECIFICA
# (l'ingrediente, la preparazione, una tecnica), non sull'aggettivo del difetto.
_PAROLE_DEBOLI = {
    "duro","dura","duri","dure","molle","molli","morbido","morbida","morbidi","morbide",
    "cotto","cotta","cotti","cotte","crudo","cruda","crudi","crude","scotto","scotta","scotti","scotte",
    "bruciato","bruciata","bruciati","bruciate","cottura","temperatura","tempo","tempi",
    "caldo","calda","caldi","calde","freddo","fredda","freddi","fredde","tiepido","tiepida",
    "secco","secca","secchi","secche","umido","umida","umidi","umide","liquido","liquida","denso","densa",
    "consistenza","colore","sapore","gusto","aspetto","odore","profumo","risultato","prodotto",
    "preparato","preparata","preparati","preparate","riuscito","riuscita","riuscite",
    "venuto","venuta","venuti","venute","fatto","fatta","fatti","fatte","problema","difetto","piatto",
    # LOTTO 13 (giro 23/12): verbi e avverbi GENERICI. «separa» agganciava la chiarificazione del
    # vino («la caseina non si separa») a una maionese impazzita: da soli non ancorano più.
    "separa","separano","separata","separato","separati","separate","separazione","separarsi",
    "diventa","diventano","diventato","diventata","mentre","aggiungo","aggiungi","aggiunge",
    "aggiunto","aggiunta","aggiunti","aggiunte","aggiungere",
}

# punteggiatura -> spazio: «impazzisce:» e «l'olio» devono diventare «impazzisce» e «olio».
_RE_PUNTEGGIATURA = re.compile(r"[^\w\s]+", re.UNICODE)


def _tokens(testo):
    """Testo minuscolo senza punteggiatura, spezzato in parole. Funzione pura."""
    return _RE_PUNTEGGIATURA.sub(" ", (testo or "").lower()).split()


def _parole_sintomo(sintomo):
    """Parole di CONTENUTO di un sintomo (>3 lettere, non stopword, senza punteggiatura). Funzione pura."""
    return set(w for w in _tokens(sintomo) if len(w) > 3 and w not in _STOP_SINTOMO)


def _rilevanza_patrimonio(parole, sintomo_protocollo):
    """Punteggio di rilevanza (int) tra le parole di contenuto del sintomo utente e il sintomo di un
    protocollo. Funzione pura, testabile senza DB. 0 = nessun match (da scartare).

    REGOLA D'ANCORA (fix carciofi->gnocchi): un match deve reggersi su almeno una parola
    SPECIFICA (non in _PAROLE_DEBOLI). Le parole generiche di difetto/processo (duro, cotto,
    temperatura...) da sole danno 0: condivise con una parola specifica danno solo un piccolo
    bonus. Cosi' i carciofi non pescano piu' ipotesi di pasta solo perche' entrambi "duri"."""
    if not parole:
        return 0
    s_tok_l = _tokens(sintomo_protocollo)
    s = " ".join(s_tok_l)
    s_tok = set(s_tok_l)
    comuni = parole & s_tok
    specifiche = {p for p in comuni if p not in _PAROLE_DEBOLI}
    if specifiche:
        deboli = len(comuni) - len(specifiche)
        return len(specifiche) * 3 + deboli  # le specifiche ancorano; le generiche danno bonus
    # nessun token specifico esatto: match debole per CONTENIMENTO, ma solo su parole
    # specifiche lunghe (>=5). Una parola generica non aggancia mai da sola.
    return sum(1 for p in parole if p not in _PAROLE_DEBOLI and len(p) >= 5 and p in s)


_DISCIPLINE_SEMPRE = {"", "trasversale"}


def _cause_dal_patrimonio(sintomo, disciplina, protocolli, limite=5):
    """LOTTO 13 — cause del PATRIMONIO per /v1/diagnosi (funzione pura, testabile senza DB).

    ``protocolli``: iterabile di (nome, data) dei nodi Protocollo con diagnosi.
    Regole (giro 23/12, «la mia maionese impazzisce» → «pH troppo alto» del vino):
    1. parole senza punteggiatura; i verbi generici (separa, diventa, aggiungo...) non ancorano;
    2. il NOME del protocollo conta: se il sintomo nomina una parola specifica che sta nel nome di
       un protocollo con diagnosi (maionese → «Maionese classica emulsionata»; se ne nomina più
       d'una vale la prima nella frase), le diagnosi di quel protocollo entrano anche se il loro sintomo usa
       altre parole («emulsione rotta»), e il nome aggiunge punteggio;
    3. filtro per INGREDIENTE/preparazione: con una parola nominata, restano solo le diagnosi dei
       protocolli che la portano nel nome o il cui sintomo la contiene;
    4. filtro per DISCIPLINA (data o dedotta): restano la stessa disciplina, «trasversale» e i
       protocolli senza disciplina; un protocollo di altra disciplina passa solo se il sintomo lo
       nomina E il sintomo della diagnosi combacia.
    Dedup per testo della causa, ordinate per punteggio, al massimo ``limite``."""
    parole = _parole_sintomo(sintomo)
    if not parole:
        return []
    specifiche = {p for p in parole if p not in _PAROLE_DEBOLI}
    disc = (disciplina or "").strip().lower()
    righe = []
    for nome, data in (protocolli or []):
        dd = data if isinstance(data, dict) else {}
        diag = [dg for dg in (dd.get("diagnosi") or []) if isinstance(dg, dict)]
        if diag:
            righe.append((nome, dd, diag, specifiche & set(_tokens(nome))))
    # parole del sintomo che nominano almeno un protocollo con diagnosi (l'ingrediente o la
    # preparazione). Ne tengo UNA: la prima nella frase, di solito il soggetto. In «la mia maionese
    # impazzisce ... aggiungo l'olio» l'àncora è «maionese», non «olio» (che è nel nome di
    # gnocco fritto all'olio, spaghetti aglio olio, pane all'olio...).
    nel_qualche_nome = set()
    for _r in righe:
        nel_qualche_nome |= _r[3]
    nominate = set()
    for _w in _tokens(sintomo):
        if _w in nel_qualche_nome:
            nominate = {_w}
            break
    scored = []
    for nome, dd, diag, nel_nome_tutte in righe:
        nel_nome = bool(nel_nome_tutte & nominate)
        p_disc = str(dd.get("disciplina", "") or "").strip().lower()
        in_disc = (not disc) or p_disc in _DISCIPLINE_SEMPRE or p_disc == disc
        if not in_disc and not nel_nome:
            continue
        # 2 per parola: un nome che combacia pesa meno di un sintomo che combacia (3 per parola)
        bonus_nome = 2 * len(nel_nome_tutte) if nel_nome else 0
        for dg in diag:
            s_dg = str(dg.get("sintomo", ""))
            if nominate and not nel_nome and not (nominate & set(_tokens(s_dg))):
                continue
            sc_s = _rilevanza_patrimonio(parole, s_dg)
            if not in_disc and sc_s <= 0:
                continue
            score = sc_s + bonus_nome
            if score > 0:
                scored.append((score, {"causa": dg.get("causa", ""), "correzione": dg.get("correzione", ""),
                                       "da_protocollo": nome, "sintomo": dg.get("sintomo", "")}))
    scored.sort(key=lambda t: -t[0])
    out, visti = [], set()
    for _sc, c in scored:
        k = (c.get("causa") or "").strip().lower()
        if k and k not in visti:
            visti.add(k)
            out.append(c)
        if len(out) >= limite:
            break
    return out


_SEGNAPOSTO_SENSORI = {"cosa osservare", "...", "vista/tatto/olfatto"}


def _togli_segnaposto_sensori(sensori):
    """Scarta i «sensori da controllare» che sono il segnaposto dello schema ricopiato dall'AI
    («vista/tatto/olfatto» — «cosa osservare»): un riquadro vuoto non aiuta. Funzione pura."""
    out = []
    for x in (sensori or []):
        if not isinstance(x, dict):
            continue
        dom = str(x.get("domanda", "") or "").strip().lower()
        sen = str(x.get("sensore", "") or "").strip().lower()
        if not dom or dom in _SEGNAPOSTO_SENSORI or sen in _SEGNAPOSTO_SENSORI:
            continue
        out.append(x)
    return out


def _fondi_cause(patrimonio, ai):
    """ONESTA' DEI DATI (funzione pura, testabile senza DB/Flask).
    Fonde le cause del PATRIMONIO (da fonte: protocolli con diagnosi, hanno `da_protocollo`)
    con quelle prodotte dall'AI (proposta). Le cause del patrimonio vanno SEMPRE PRIMA.
    Dedup per testo della causa, case-insensitive: se l'AI ripropone una causa già nel
    patrimonio, si tiene quella del patrimonio (è da fonte) e si scarta il duplicato AI.
    Con AI vuota/None torna solo il patrimonio.
    """
    out = []
    visti = set()

    def _chiave(c):
        return str((c or {}).get("causa", "")).strip().lower()

    for c in (patrimonio or []):
        if not isinstance(c, dict):
            continue
        k = _chiave(c)
        if not k or k in visti:
            continue
        visti.add(k)
        out.append(c)
    for c in (ai or []):
        if not isinstance(c, dict):
            continue
        k = _chiave(c)
        if not k or k in visti:
            continue
        visti.add(k)
        out.append(c)
    return out


@bp.after_request
def _inietta_evidence(response):
    """Confidence Layer: aggiunge il badge evidence a TUTTE le risposte del Flavour (/v1/abbina),
    qualunque percorso di return abbiano usato. Legge il livello rilevato in request.environ."""
    try:
        if request.path.startswith("/v1/abbina/") and response.content_type and "json" in response.content_type:
            import json as _je
            _ev = request.environ.get("_evidence_level")
            _lang_req = request.args.get("lang", "it")
            data = _je.loads(response.get_data(as_text=True))
            # FIX TRADUZIONE: ritraduco la dicitura 'composto' se è rimasta in italiano ma lang è en/es
            # (succede per gli ingredienti del Knowledge Layer italiano).
            if isinstance(data, dict) and _lang_req in ("en", "es") and data.get("abbinamenti"):
                _MAP_DIC = {
                    "affinità molto alta": {"en": "very high affinity", "es": "afinidad muy alta"},
                    "affinità alta": {"en": "high affinity", "es": "afinidad alta"},
                    "affinità media": {"en": "medium affinity", "es": "afinidad media"},
                    "affinità presente": {"en": "some affinity", "es": "afinidad presente"},
                    "affinità debole": {"en": "weak affinity", "es": "afinidad débil"},
                }
                for _ab in data["abbinamenti"]:
                    _c = _ab.get("composto", "")
                    if _c in _MAP_DIC:
                        _ab["composto"] = _MAP_DIC[_c][_lang_req]
                        _tradotto = True
            if isinstance(data, dict) and "abbinamenti" in data:
                _cambiato = locals().get("_tradotto", False)
                # evidence: aggiungo se manca
                _ll = _lang_req if _lang_req in ("it", "en", "es") else "it"
                if "evidence" not in data:
                    _ev = _classifica_evidence(data, _ev)
                    data["evidence"] = _ev
                    # etichette UI brevi del badge evidence, servite secondo ?lang
                    _EVIDENCE_LABEL = {
                        "A": {"it": "Dato molecolare verificato",
                              "en": "Verified molecular data",
                              "es": "Dato molecular verificado"},
                        "B": {"it": "Profilo ereditato da ingrediente equivalente",
                              "en": "Profile inherited from an equivalent ingredient",
                              "es": "Perfil heredado de un ingrediente equivalente"},
                        "C": {"it": "Suggerimento AI (non verificato molecolarmente)",
                              "en": "AI suggestion (not molecularly verified)",
                              "es": "Sugerencia de IA (no verificada molecularmente)"},
                    }
                    data["evidence_label"] = _EVIDENCE_LABEL.get(_ev, {}).get(_ll, "")
                    _cambiato = True
                # CONFIDENCE SCORE 0-100: sempre, su ogni abbinamento che non ce l'ha già
                _ev_finale = data.get("evidence", _ev or "C")
                _peso_ev = {"A": 1.0, "B": 0.75, "C": 0.5}.get(_ev_finale, 0.5)
                for _ab in data.get("abbinamenti", []):
                    if "confidence" in _ab:
                        continue
                    try:
                        _ov = float(_ab.get("overlap", 0))
                    except Exception:
                        _ov = 0
                    # scala ONESTA: overlap 22+ = forte (A), 11-21 = interessante (B), sotto 11 = esplorativo (C).
                    # Curva radice ma con soglia più alta per "forte": non si dichiara "forte" un overlap 10.
                    import math as _mh
                    if _ov > 0:
                        _base = min(100, (_mh.sqrt(_ov / 40.0)) * 100)
                    else:
                        _base = 40
                    _ab["confidence"] = int(round(_base * _peso_ev))
                    _cambiato = True
                # RANKING A 3 LIVELLI (revisori): mai "allarme debole", ma livelli positivi.
                # A=forte, B=interessante, C=esplorazione creativa (dichiarata, non un difetto).
                # nome del livello: etichetta UI breve servita secondo ?lang
                _LIVELLO_NOME = {
                    "A": {"it": "Compatibilità forte", "en": "Strong compatibility", "es": "Compatibilidad fuerte"},
                    "B": {"it": "Compatibilità interessante", "en": "Interesting compatibility", "es": "Compatibilidad interesante"},
                    "C": {"it": "Esplorazione creativa", "en": "Creative exploration", "es": "Exploración creativa"},
                }
                for _ab in data.get("abbinamenti", []):
                    _cf = _ab.get("confidence", 50)
                    if _cf >= 55:
                        _ab["livello"] = "A"
                    elif _cf >= 30:
                        _ab["livello"] = "B"
                    else:
                        _ab["livello"] = "C"
                    _ab["livello_nome"] = _LIVELLO_NOME[_ab["livello"]][_ll]
                    _cambiato = True
                if _cambiato:
                    response.set_data(_je.dumps(data, ensure_ascii=False))
    except Exception:
        pass
    return response

# mappa italiano → nome Ahn (inglese), condivisa tra /abbina e /menu/proposte
_ALIAS_AHN = {
    "pomodoro":"tomato","limone":"lemon","aglio":"garlic","cipolla":"onion",
    "burro":"butter","panna":"cream","latte":"milk","uova":"egg","uovo":"egg",
    "basilico":"basil","prezzemolo":"parsley","rosmarino":"rosemary","timo":"thyme","menta":"mint",
    "cioccolato":"cocoa","caffe":"coffee","caffè":"coffee","espresso":"espresso",
    "fragola":"strawberry","lampone":"raspberry","mela":"apple","pera":"pear","banana":"banana",
    "arancia":"orange","limetta":"lime","lime":"lime","zenzero":"ginger","pepe":"black_pepper",
    "sale":"salt","aceto":"vinegar","vino":"wine","birra":"beer","rum":"rum","whisky":"whiskey",
    "gin":"gin","vodka":"vodka","salmone":"salmon","tonno":"tuna","gambero":"shrimp",
    "manzo":"beef","pollo":"chicken","maiale":"pork","agnello":"lamb","formaggio":"cheese",
    "parmigiano":"parmesan","mozzarella":"mozzarella","olio":"olive_oil","sesamo":"sesame",
    "mandorla":"almond","nocciola":"hazelnut","noci":"walnut","ananas":"pineapple","mango":"mango",
    "cocco":"coconut","zucca":"pumpkin","carota":"carrot","sedano":"celery","funghi":"mushroom",
    "tè":"tea","te":"tea","miele":"honey","zucchero":"sugar","peperoncino":"chili","melanzana":"eggplant",
    "prosciutto":"prosciutto","pancetta":"bacon","gorgonzola":"blue_cheese","ricotta":"ricotta",
    "pecorino":"pecorino","zucchine":"zucchini","rucola":"arugula","radicchio":"radicchio",
    "finocchio":"fennel","carciofo":"artichoke","asparago":"asparagus","spinaci":"spinach",
    "cavolo":"cabbage","broccolo":"broccoli","fico":"fig","albicocca":"apricot","pesca":"peach",
    "prugna":"plum","melograno":"pomegranate","mirtillo":"blueberry","pompelmo":"grapefruit",
    "bergamotto":"bergamot","uva":"grape","castagna":"chestnut","baccalà":"cod","acciuga":"anchovy",
    "polpo":"octopus","calamaro":"squid","orata":"sea_bream","branzino":"sea_bass","sgombro":"mackerel",
    "vongola":"clam","cozza":"mussel","ostrica":"oyster","riso":"rice","farina":"flour","pane":"bread",
    "salvia":"sage","alloro":"bay_leaf","origano":"oregano","noce moscata":"nutmeg","cardamomo":"cardamom",
    "zafferano":"saffron","cannella":"cinnamon","vaniglia":"vanilla","pistacchio":"pistachio",
    "campari":"amaro","aperol":"amaro","amaro":"amaro","vermouth":"vermouth","prosecco":"sparkling_wine",
    "cacao":"cocoa","caramello":"caramel","cetriolo":"cucumber","anguria":"watermelon","melone":"melon",
    # --- ampliamento copertura (nomi EN USDA-friendly; il motore search verifica il match) ---
    "patata":"potato","patata dolce":"sweet_potato","peperone":"bell_pepper","porro":"leek",
    "scalogno":"shallot","rapa":"turnip","barbabietola":"beet","cavolfiore":"cauliflower",
    "cavolo nero":"kale","fagiolini":"green_beans","piselli":"peas","lenticchie":"lentils",
    "ceci":"chickpeas","fava":"fava_beans","mais":"corn","lattuga":"lettuce","bietola":"swiss_chard",
    "indivia":"endive","scarola":"escarole","cavoletti di bruxelles":"brussels_sprouts","ravanello":"radish",
    "rabarbaro":"rhubarb","capperi":"capers","olive":"olives",
    "ciliegia":"cherry","uvetta":"raisins","uva passa":"raisins","dattero":"dates","kiwi":"kiwifruit",
    "papaya":"papaya","frutto della passione":"passion_fruit","ribes":"currants","mora":"blackberry",
    "cachi":"persimmon","mandarino":"tangerine","mirtillo rosso":"cranberry","ribes nero":"black_currant",
    "pinoli":"pine_nuts","anacardi":"cashew","arachidi":"peanut","pecan":"pecan","noce pecan":"pecan",
    "macadamia":"macadamia","noce brasiliana":"brazil_nut","semi di girasole":"sunflower_seeds",
    "semi di zucca":"pumpkin_seeds","semi di lino":"flaxseed","semi di chia":"chia_seeds","semi di papavero":"poppy_seeds",
    "coriandolo":"cilantro","aneto":"dill","erba cipollina":"chives","dragoncello":"tarragon",
    "maggiorana":"marjoram","curcuma":"turmeric","cumino":"cumin","chiodi di garofano":"cloves",
    "anice":"anise","anice stellato":"star_anise","ginepro":"juniper_berries","paprika":"paprika",
    "senape":"mustard","pepe bianco":"white_pepper","cayenna":"cayenne",
    "yogurt":"yogurt","provolone":"provolone","panna acida":"sour_cream","lievito":"yeast",
    "farina di mais":"cornmeal","semola":"semolina","avena":"oats","orzo":"barley","segale":"rye",
    "grano saraceno":"buckwheat","quinoa":"quinoa","couscous":"couscous",
    "nasello":"hake","trota":"trout","sogliola":"sole","seppia":"cuttlefish","aragosta":"lobster",
    "granchio":"crab","capesante":"scallop","pesce spada":"swordfish","sardina":"sardine","aringa":"herring",
    "tacchino":"turkey","anatra":"duck","coniglio":"rabbit","vitello":"veal",
    "olio di girasole":"sunflower_oil","olio di cocco":"coconut_oil","latte di cocco":"coconut_milk",
    "margarina":"margarine","maionese":"mayonnaise","salsa di soia":"soy_sauce","miso":"miso","tahini":"tahini",
    "tequila":"tequila","brandy":"brandy","sake":"sake","pomodorino":"tomato",
}
def _alias_ahn(nome):
    """Mappa un nome ingrediente (IT o EN) al nodo Ahn, o None."""
    if not nome: return None
    k = nome.lower().strip().replace("_"," ")
    if k in _ALIAS_AHN: return _ALIAS_AHN[k]
    # prova diretto (già inglese)
    kn = k.replace(" ","_")
    return _ALIAS_AHN.get(k) or (kn if kn.isalpha() or "_" in kn else None)


# ── NEGOZI VINO/BIRRA ───────────────────────────────────────────────────
# Tutti SPENTI per default con l'unica bandiera LINK_NEGOZI_ATTIVI (affiliati.py).
# Nessun programma di affiliazione e' attivo oggi (Vivino: nessun programma aperto per
# l'Italia; Tannico: Webgains; Callmewine: da verificare) e per gli alcolici serve prima
# il parere dell'avvocato (L. 125/2001, art. 13). Quando ci sara' una rete approvata,
# _link_vino_birra va riscritta col deeplink della rete al posto del parametro.
# Variabili per i tag (facoltative): TANNICO_TAG, VIVINO_TAG, CALLMEWINE_TAG
# ("ref=abc", "?ref=abc" o "abc"); vengono aggiunte come parametro con urllib.parse.
import affiliati

def _classifica_bevanda(query):
    """Classifica una bevanda come 'vino' o 'birra' in modo affidabile (era il bug: IPA->vino).
    Usa liste di stili/nomi noti. Default prudente: se incerto, 'vino' (piu' comune negli abbinamenti)."""
    q = (query or "").lower()
    _BIRRA = ("ipa", "lager", "pilsner", "pils", "stout", "porter", "ale", "weiss", "weizen",
              "blanche", "saison", "tripel", "dubbel", "bock", "helles", "gose", "sour ale",
              "barleywine", "barley wine", "apa", "neipa", "birra", "beer", "hazy", "witbier",
              "kolsch", "kellerbier", "marzen", "dunkel", "schwarzbier", "trappist", "lambic")
    _VINO = ("barolo", "amarone", "chianti", "brunello", "nebbiolo", "sangiovese", "merlot",
             "cabernet", "primitivo", "aglianico", "montepulciano", "nero d'avola", "vermentino",
             "chardonnay", "sauvignon", "riesling", "verdicchio", "fiano", "greco", "falanghina",
             "prosecco", "franciacorta", "champagne", "spumante", "moscato", "passito", "gewurz",
             "pinot", "traminer", "lambrusco", "cerasuolo", "rose", "rosato", "vino", "wine",
             "bianco", "rosso", "barbera", "dolcetto", "valpolicella", "soave", "gavi")
    for k in _BIRRA:
        if k in q:
            return "birra"
    for k in _VINO:
        if k in q:
            return "vino"
    return "vino"  # default prudente

def _link_vino_birra(query, categoria="vino"):
    """Link di ricerca verso i negozi per un vino/birra. Lista VUOTA se LINK_NEGOZI_ATTIVI
    e' spenta (default). URL costruiti con urllib.parse (prima: '?q=...?ref=' rotto)."""
    if not affiliati.negozi_attivi():
        return []
    query = (query or "").strip()
    if not query:
        return []
    if categoria in ("vino", "wine"):
        candidati = [
            ("Tannico", "https://www.tannico.it/catalogsearch/result/", [("q", query)], "TANNICO_TAG"),
            ("Vivino", "https://www.vivino.com/search/wines", [("q", query)], "VIVINO_TAG"),
            ("Callmewine", "https://www.callmewine.com/ricerca", [("q", query)], "CALLMEWINE_TAG"),
        ]
    else:  # birra
        candidati = [
            ("Vivino", "https://www.vivino.com/search", [("q", query)], "VIVINO_TAG"),
        ]
    links = []
    for store, base, param, tag_env in candidati:
        url = affiliati.url_negozio(base, param, tag_env)
        if url:
            links.append({"store": store, "url": url})
    if categoria not in ("vino", "wine"):
        # Amazon segue le regole Amazon: tag + bandiera di ricerca, altrimenti niente.
        amz = affiliati.amazon_ricerca_url(query + " birra artigianale")
        if amz:
            links.append({"store": "Amazon", "url": amz})
    return links


def _campi_link_negozi(links, lang="it"):
    """Testi di trasparenza per una lista di link negozi. Vuoto se non ci sono link."""
    out = {}
    if not links:
        return out
    if any(l.get("store") == "Amazon" for l in links):
        out.update(affiliati.campi_trasparenza(lang))
    if any(l.get("store") != "Amazon" for l in links) and any(
            os.environ.get(k, "").strip() for k in ("TANNICO_TAG", "VIVINO_TAG", "CALLMEWINE_TAG")):
        out["disclosure"] = "Link affiliati: acquistando tramite questi link supporti Matter senza costi aggiuntivi."
    out["rel"] = affiliati.REL_LINK_AFFILIATI
    return out


def _estrai_nome_bevanda(testo):
    """Estrae un nome di vino/birra ricercabile dal testo descrittivo dell'abbinamento.
    Es. 'Un rosso strutturato (Barolo, Amarone)' → 'Barolo'.
    Cerca prima nomi tra parentesi (spesso i nomi propri), poi parole capitalizzate."""
    import re as _re
    if not testo:
        return ""
    # 1) nomi tra parentesi (es. "(Barolo, Amarone)")
    m = _re.search(r"\(([^)]+)\)", testo)
    if m:
        primo = m.group(1).split(",")[0].split("/")[0].strip()
        if primo:
            return primo
    # 2) parole capitalizzate (nomi propri/stili di vini/birre)
    # rimuovo prima gli articoli iniziali così non "mangiano" la parola dello stile
    ignora = {"Un", "Una", "Uno", "Il", "La", "Le", "Lo", "Per", "Con", "Dalle", "Delle", "Dei"}
    # togli gli articoli capitalizzati dal testo prima del match
    testo_pulito = _re.sub(r"\b(Un|Una|Uno|Il|La|Le|Lo|Per|Con)\b\s*", "", testo)
    parole = _re.findall(r"\b([A-ZÀ-Ù][a-zà-ù]{2,}(?:\s[A-ZÀ-Ù][a-zà-ù]+)?)\b", testo_pulito)
    for p in parole:
        if p.split()[0] not in ignora:
            return p
    return ""


# Salvataggio nella tabella `ricette` (genera-ricetta e twist con salva=true): serve un utente
# autenticato. Il controllo sta PRIMA della generazione AI (niente generazione sprecata).
# Token come nel resto dell'app: header X-Token, campo "token" del corpo o Authorization: Bearer.
_SALVA_SERVE_ACCESSO = {
    "errore": "autenticazione_richiesta",
    "messaggio": "Per salvare la ricetta devi accedere al tuo account. "
                 "Senza salvare puoi generarla lo stesso."}


def _utente_per_salvare(body):
    tok = (request.headers.get("X-Token", "") or (body or {}).get("token", "")
           or request.headers.get("Authorization", "").replace("Bearer ", "")).strip()
    return _utente_da_token(tok) if tok else None


@bp.route("/v1/genera-ricetta", methods=["POST"])
def genera_ricetta_endpoint():
    """Recipe Builder AI: genera una ricetta strutturata dai dati reali del grafo.
    Body JSON: {richiesta: 'un dolce al cioccolato', disciplina: 'pasticceria', lang: 'it', salva: false}
    Se salva=true, persiste la ricetta generata nel DB (con id ric-gen-<slug>).

    Sprint 1: la generazione è vincolata dal CONTRATTO PIATTO (contratto_piatto.py) che impedisce
    le allucinazioni (Tiramisù Gratinato) classificando la famiglia e vietando le tecniche
    incompatibili, senza spegnere la funzione."""
    from db import carica_grafo
    # rate limit stretto: genera-ricetta chiama l'AI, va protetto dal loop che brucia credito.
    # Revisore 19/12 notte: conta per utils.ip_client() (IP messo dall'edge, X-Real-IP), mai per
    # X-Forwarded-For a sinistra o per il solo X-Device-Id (li scrive il client). Budget
    # "ricetta:" condiviso con /v1/genera-ricetta-async.
    from utils import entro_limite_ai_pubblico
    if not entro_limite_ai_pubblico("ricetta:"):
        return jsonify({"errore":"rate_limit","messaggio":"Troppe generazioni. Attendi un minuto."}), 429
    body = request.json or {}
    richiesta = body.get("richiesta", "").strip()
    disciplina = body.get("disciplina", "cucina")
    lang = body.get("lang", "it")
    salva = bool(body.get("salva", False))
    if not richiesta:
        return jsonify({"errore": "richiesta mancante (es. 'un dolce al cioccolato')"}), 400
    if salva and not _utente_per_salvare(body):
        return jsonify(_SALVA_SERVE_ACCESSO), 401
    # Chiusura bypass B3: stesso tetto giornaliero della versione async (prima la sincrona non
    # l'aveva e aggirava i 30 al giorno). Contato dopo i controlli 400/401: una richiesta
    # rifiutata per dati mancanti non consuma il tetto.
    _rifiuto = _tetto_generazioni_giorno()
    if _rifiuto is not None:
        return _rifiuto
    try:
        from builder import genera_ricetta
        db = carica_grafo()
        # Genero in IT (veloce, sotto il timeout worker). Le traduzioni EN/ES NON si fanno in-request
        # (3 chiamate AI sforano i 30s): la ricetta salvata resta con nome_en=NULL, e il batch
        # /admin/traduci-ricette la traduce dopo (flusso trilingue garantito, ma asincrono).
        risultato = genera_ricetta(db, richiesta, disciplina=disciplina, lang="it")
        # FILTRO SENSATEZZA: NON rigenero più dentro la request (una seconda chiamata AI completa
        # faceva sforare i 30s del worker Railway → 500). La sensatezza resta come nota informativa:
        # il frontend può segnalare "abbinamento audace" senza bloccare la generazione.
        _sens = risultato.get("_sensatezza", {})
        if _sens and not _sens.get("ok", True) and not risultato.get("errore"):
            risultato["_nota_abbinamento"] = "Abbinamento audace: ingredienti con affinità non convenzionale."
        if risultato.get("errore"):
            return jsonify(risultato), 422
        # VERIFICA ANTI-ERESIE: controlla la ricetta contro le regole canoniche (no panna nella carbonara ecc.)
        try:
            from verificatore_ricette import verifica_ricetta
            verifica = verifica_ricetta(risultato.get("nome",""), risultato.get("ingredienti",[]))
            risultato["_verifica"] = verifica
            # se ci sono ERESIE GRAVI, non salvo automaticamente: serve revisione (verifica SEMPRE)
            if not verifica["ok"]:
                salva = False
                risultato["_bloccata"] = True
                risultato["_motivo_blocco"] = verifica["errori_gravi"]
        except Exception as _ve:
            risultato["_verifica"] = {"ok": True, "nota": "verificatore non disponibile"}
        # CONTRATTO PIATTO: se il red team ha trovato un'incoerenza (tiramisù gratinato, gelato coi
        # gamberi), NON restituisco la fusione assurda. Cerco il piatto BASE fedele tra le canoniche
        # e restituisco quello, con una nota che spiega come aggiungere a parte l'elemento richiesto.
        if risultato.get("_incoerente"):
            salva = False
            try:
                from db import carica_grafo as _cg
                _db2 = _cg()
                # estraggo il nome-base: la prima parola-chiave del piatto (tiramisù, gelato...)
                _fam = (risultato.get("_coerenza") or {}).get("famiglia", "")
                _base = richiesta.lower().split(" con ")[0].split(" saltat")[0].split(" gratin")[0].strip()
                # cerco prima un nome che INIZIA con la parola base (più fedele), poi che la contiene
                _rows = _db2.execute(
                    "SELECT nome, disciplina, descrizione, ingredienti, fenomeni, tecniche, numeri, "
                    "punto_critico, procedimento, esperimento, difficolta, porzioni, tempo_prep, "
                    "tempo_cottura FROM ricette WHERE lower(nome) LIKE %s "
                    "ORDER BY (CASE WHEN lower(nome) LIKE %s THEN 0 ELSE 1 END), length(nome) LIMIT 1",
                    ("%" + _base[:20] + "%", _base[:15] + "%")).fetchall()
                if _rows:
                    _r = _rows[0]
                    def _jj(v):
                        if v is None: return None
                        return v if isinstance(v,(list,dict)) else (json.loads(v) if isinstance(v,str) and v.strip()[:1] in '[{' else v)
                    _fedele = {"nome": _r["nome"], "disciplina": _r["disciplina"], "descrizione": _r["descrizione"],
                        "ingredienti": _jj(_r["ingredienti"]) or [], "fenomeni": _jj(_r["fenomeni"]) or [],
                        "tecniche": _jj(_r["tecniche"]) or [], "numeri": _jj(_r["numeri"]) or {},
                        "punto_critico": _r["punto_critico"], "procedimento": _jj(_r["procedimento"]) or [],
                        "esperimento": _r["esperimento"], "difficolta": _r["difficolta"],
                        "porzioni": _r["porzioni"], "tempo_prep": _r["tempo_prep"], "tempo_cottura": _r["tempo_cottura"],
                        "_certificata": True,
                        "_nota_contratto": "Ho tenuto il piatto fedele alla sua natura. La variante che "
                            "hai chiesto non è compatibile con questo tipo di preparazione: se vuoi un "
                            "elemento in più (es. una parte croccante), va aggiunto a parte senza snaturare il piatto."}
                    return jsonify({"ricetta": _fedele, "certificata": True, "corretta_da_contratto": True})
            except Exception:
                pass
        # salvataggio opzionale — salva TUTTI i campi, incluse procedimento/applicazioni e le 3 lingue
        if salva and risultato.get("nome"):
            try:
                import re as _re, json as _j2, unicodedata
                from db import _get_conn, _release_conn
                nome = risultato["nome"]
                slug = unicodedata.normalize("NFKD", nome.lower()).encode("ascii","ignore").decode()
                slug = _re.sub(r"[^a-z0-9]+","-",slug).strip("-")[:40]
                rid = f"ric-gen-{slug}"
                conn = _get_conn(); cur = conn.cursor()
                cur.execute("""
                    INSERT INTO ricette (id,nome,disciplina,descrizione,ingredienti,fenomeni,tecniche,numeri,
                        punto_critico,abbinamenti,procedimento,applicazioni,tempo_prep,tempo_cottura,difficolta,porzioni)
                    VALUES (%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s,%s,%s)
                    ON CONFLICT (id) DO NOTHING
                """, (rid, nome, disciplina, risultato.get("descrizione",""),
                      _j2.dumps(risultato.get("ingredienti",[]),ensure_ascii=False),
                      _j2.dumps(risultato.get("fenomeni",[]),ensure_ascii=False),
                      _j2.dumps(risultato.get("tecniche",[]),ensure_ascii=False),
                      _j2.dumps(risultato.get("numeri",{}),ensure_ascii=False),
                      risultato.get("punto_critico",""),
                      _j2.dumps(risultato.get("abbinamenti",{}),ensure_ascii=False),
                      _j2.dumps(risultato.get("procedimento",[]),ensure_ascii=False),
                      _j2.dumps(risultato.get("applicazioni",[]),ensure_ascii=False),
                      risultato.get("tempo_prep"), risultato.get("tempo_cottura"),
                      risultato.get("difficolta",""), risultato.get("porzioni","")))
                conn.commit(); cur.close(); _release_conn(conn)
                risultato["_salvata"] = True
                risultato["id"] = rid
            except Exception as se:
                risultato["_salvata"] = False
                risultato["_errore_salvataggio"] = _testo_errore(se)
        # evento funnel: activation (l'utente ha generato la sua prima ricetta = ha visto il valore)
        try:
            import oss
            _tok = request.headers.get("X-Token","") or body.get("token","")
            _uid = _utente_da_token(_tok) if _tok else None
            if _uid and not risultato.get("errore"):
                oss.funnel_write("activation", user_id=_uid,
                                 utm_campaign=body.get("utm_campaign"), utm_content=body.get("utm_content"))
        except Exception:
            pass
        return jsonify(risultato)
    except Exception as e:
        # se l'AI è giù / credito finito, risposta pulita 503 invece di 500 HTML
        _m = str(e).lower()
        if any(k in _m for k in ["api_key","anthropic","mistral","credit","billing","rate","timeout","gateway","503","429"]):
            return _ai_giu_response()
        import traceback
        return jsonify({"errore": _testo_errore(e)}), 500

@bp.route("/v1/abbina-bevanda")
def abbina_bevanda():
    """Dato un abbinamento vino/birra (query testuale), restituisce l'abbinamento.
    ?q=Barolo&cat=vino  oppure  ?q=IPA&cat=birra
    NB: i link e-commerce sono SPENTI (il rilevamento categoria sbagliava, es. IPA->vino,
    e nessun programma di affiliazione e' attivo). Unica bandiera per tutti i negozi:
    LINK_NEGOZI_ATTIVI (env, default off; prima era ABBINA_BEVANDA_LINK_ATTIVI)."""
    query = request.args.get("q", "").strip()
    cat = request.args.get("cat", "").strip()
    if not query:
        return jsonify({"errore": "query mancante (?q=...)"}), 400
    # rilevamento categoria robusto: se non esplicito, classifico (IPA=birra, Barolo=vino)
    if cat not in ("vino", "birra", "wine"):
        cat = _classifica_bevanda(query)
    risp = {
        "query": query,
        "categoria": cat,
        "beta": True,
        "nota": "Suggerimento di categoria. Gli abbinamenti commerciali sono in preparazione.",
    }
    risp["links"] = _link_vino_birra(query, cat)   # [] se LINK_NEGOZI_ATTIVI e' spenta
    risp.update(_campi_link_negozi(risp["links"], request.args.get("lang", "it")))
    return jsonify(risp)


# ── ATTREZZATURA per tecnica ────────────────────────────────────────────
ATTREZZATURA_TECNICA = {
    "tec-shake": ["shaker boston professionale", "strainer cocktail", "jigger dosatore"],
    "tec-stir": ["mixing glass yarai", "bar spoon", "julep strainer"],
    "tec-muddle": ["muddler professionale", "pestello cocktail"],
    "tec-milk-punch": ["colino fine maglia", "carta filtro superbag"],
    "tec-fat-washing-tecnica": ["contenitore infusione", "colino fine"],
    "tec-carbonatazione-tecnica": ["soda maker professionale", "cilindro co2"],
    "tec-estrazione-espresso": ["macchina espresso", "macinacaffe conico", "tamper 58mm"],
    "tec-tamping": ["tamper 58mm calibrato", "tamping station"],
    "tec-pour-over": ["v60 hario", "kettle collo cigno", "bilancia caffe"],
    "tec-vaporizzazione-latte": ["lancia vapore", "bricco montalatte acciaio", "termometro latte"],
    "tec-mantecatura": ["mantecatore gelato domestico", "spatola gelato"],
    "tec-pastorizzazione-gelato": ["pastorizzatore", "termometro cucina digitale"],
    "tec-bilanciamento-mix": ["rifrattometro brix", "bilancia precisione 0.1g"],
    "tec-raschiatura-granita": ["vassoio inox basso", "forchetta granita"],
    "tec-temperaggio": ["termometro cioccolato", "marmo temperaggio", "spatola offset"],
    "tec-laminazione": ["matterello professionale", "raschietto pasta"],
    "tec-macaronage": ["tappetino macaron silicone", "sac a poche", "bocchette lisce"],
    "tec-cottura-zucchero": ["termometro zucchero", "pentolino rame"],
    "tec-montatura": ["planetaria", "frusta acciaio", "ciotola inox"],
    "tec-impasto": ["planetaria gancio", "tarocco pasta"],
    "tec-pieghe": ["ciotola impasto", "tarocco"],
    "tec-formatura": ["banneton cestino lievitazione", "tarocco"],
    "tec-scoring": ["lame scoring pane grignette", "coltello lametta"],
    "tec-autolisi": ["ciotola grande", "bilancia cucina"],
    "tec-sous-vide-tecnica": ["roner sous vide", "sacchetti sottovuoto", "macchina sottovuoto"],
    "tec-frittura": ["termometro frittura", "friggitrice", "ragno frittura"],
    "tec-brasatura-tecnica": ["cocotte ghisa", "termometro sonda"],
    "tec-emulsione": ["frullatore immersione", "frusta"],
    "tec-tagli": ["coltello chef professionale", "tagliere", "acciaino affilatura"],
    "tec-fermentazione-lattica": ["barattoli fermentazione", "pesi fermentazione vetro"],
    "tec-affumicatura": ["affumicatore", "chips legno affumicatura"],
    "tec-curing": ["contenitore stagionatura", "bilancia precisione"],
    "tec-mash": ["pentola cotta birra", "termometro mash", "mulino malto"],
    "tec-dry-hopping-tecnica": ["sacchetto luppolo", "fermentatore"],
    "tec-vinificazione-bianco": ["densimetro mosto", "damigiana", "gorgogliatore"],
    "tec-macerazione": ["tino fermentazione", "follatore"],
}

# match per parole chiave: le tecniche NUOVE del grafo hanno id diversi dal dizionario storico.
# Invece di id rigidi, cerchiamo termini nel nome/id della tecnica -> attrezzature giuste.
ATTREZZATURA_KEYWORD = {
    "shake": ["shaker boston professionale","strainer cocktail","jigger dosatore"],
    "stir": ["mixing glass yarai","bar spoon","julep strainer"],
    "muddle": ["muddler professionale","pestello cocktail"],
    "espresso": ["macchina espresso","macinacaffe conico","tamper 58mm"],
    "tamp": ["tamper 58mm calibrato","tamping station"],
    "pour-over": ["v60 hario","kettle collo cigno","bilancia caffe"],
    "latte": ["lancia vapore","bricco montalatte acciaio","termometro latte"],
    "mantec": ["mantecatore gelato","spatola gelato"],
    "temperagg": ["termometro cioccolato","marmo temperaggio","spatola offset"],
    "lamina": ["matterello professionale","raschietto pasta"],
    "impast": ["planetaria gancio","tarocco pasta"],
    "piegh": ["ciotola impasto","tarocco"],
    "formatura": ["banneton cestino lievitazione","tarocco"],
    "autolisi": ["ciotola grande","bilancia cucina"],
    "sous-vide": ["roner sous vide","sacchetti sottovuoto","macchina sottovuoto"],
    "sottovuoto": ["roner sous vide","sacchetti sottovuoto","macchina sottovuoto"],
    "friggit": ["termometro frittura","friggitrice","ragno frittura"],
    "frittura": ["termometro frittura","friggitrice","ragno frittura"],
    "brasat": ["cocotte ghisa","termometro sonda"],
    "emulsion": ["frullatore immersione","frusta"],
    "taglio": ["coltello chef professionale","tagliere","acciaino affilatura"],
    "fermentazione": ["barattoli fermentazione","pesi fermentazione vetro"],
    "affumicat": ["affumicatore","chips legno affumicatura"],
    "frollatura": ["contenitore stagionatura","bilancia precisione"],
    "curing": ["contenitore stagionatura","bilancia precisione"],
    "mash": ["pentola cotta birra","termometro mash","mulino malto"],
    "dry-hop": ["sacchetto luppolo","fermentatore"],
    "luppol": ["sacchetto luppolo","fermentatore"],
    "vinifica": ["densimetro mosto","damigiana","gorgogliatore"],
    "macera": ["tino fermentazione","follatore"],
    "carbonatazione": ["soda maker professionale","cilindro co2"],
    "reverse": ["termometro sonda wireless","roner sous vide","griglia ghisa"],
    "oliocottura": ["termometro sonda","pentola bassa","olio evo"],
    "confit": ["termometro sonda","pentola bassa"],
    "sferificaz": ["siringa sferificazione","alginato","cucchiaio dosatore"],
    "gelificaz": ["agar agar","gellan","bilancia precisione 0.1g"],
    "affinamento": ["contenitore stagionatura","termometro cantina"],
    "essicca": ["essiccatore alimentare","termometro forno"],
    "montatura": ["planetaria","frusta acciaio","ciotola inox"],
    "cottura-zucchero": ["termometro zucchero","pentolino rame"],
    "caramellizz": ["termometro zucchero","pentolino rame"],
    "vapore": ["cestello vapore","termometro sonda"],
    "brew": ["v60 hario","kettle collo cigno","bilancia caffe"],
    "wok": ["wok acciaio al carbonio","paletta wok","fornello wok alta potenza"],
    "salt": ["wok acciaio al carbonio","paletta wok"],
    "tandoor": ["forno tandoor","spiedini tandoor","pietra refrattaria"],
    "tikka": ["spiedini acciaio","pietra refrattaria","griglia"],
    "nixtamal": ["pentola acciaio","colino a maglia fine","calce alimentare E526"],
    "tortilla": ["pressa per tortillas","comal piastra","carta forno"],
    "koji": ["fermentatore temperatura controllata","termometro sonda","spore koji"],
    "kansui": ["bilancia precisione 0.1g","carbonato di sodio","macchina per pasta"],
    "tadka": ["padellino tadka","pestello spezie","colino a rete"],
    "mochi": ["mortaio grande","pestello legno","stampi mochi"],
    "vapore-bao": ["cestello bambu vapore","carta forno","pentola wok"],
}

def _attrezzatura_per_tecnica(tecnica_id, tecnica_nome=""):
    """Trova le attrezzature per una tecnica: prima l'id esatto (dizionario storico),
    poi match per parola chiave su id+nome (per le tecniche nuove del grafo)."""
    if tecnica_id in ATTREZZATURA_TECNICA:
        return ATTREZZATURA_TECNICA[tecnica_id]
    testo = (str(tecnica_id) + " " + str(tecnica_nome)).lower()
    for chiave, lista in ATTREZZATURA_KEYWORD.items():
        if chiave in testo:
            return lista
    return []

@bp.route("/v1/attrezzatura/<tecnica_id>")
def attrezzatura_tecnica(tecnica_id):
    """Utensili consigliati per una tecnica; link Amazon solo se affiliati.py lo consente.
    Match per id esatto o per parola chiave (tecniche nuove del grafo)."""
    # recupero il nome della tecnica dal grafo per il match a parole chiave
    tecnica_nome = ""
    try:
        from db import carica_grafo
        r = carica_grafo().execute("SELECT name FROM nodes WHERE id=?", (tecnica_id,)).fetchone()
        if r: tecnica_nome = r["name"]
    except Exception:
        pass
    utensili = _attrezzatura_per_tecnica(tecnica_id, tecnica_nome)
    if not utensili:
        return jsonify({"tecnica": tecnica_id, "attrezzatura": [],
                        "nota": "Nessuna attrezzatura specifica mappata per questa tecnica."})
    # "url": link di ricerca Amazon solo con AMAZON_TAG + AMAZON_LINK_RICERCA_ATTIVI=1,
    # altrimenti null (affiliati.py). /lab/<nome> usa solo "nome".
    items = [{"nome": u, "url": affiliati.amazon_ricerca_url(u)} for u in utensili]
    out = {"tecnica": tecnica_id, "attrezzatura": items}
    if any(i["url"] for i in items):
        out.update(affiliati.campi_trasparenza(request.args.get("lang", "it")))
    return jsonify(out)

@bp.route("/v1/prodotto")
def prodotto_affiliato():
    """Link negozio per un prodotto/ingrediente specializzato. ?q=destrosio+gelateria
    Amazon + Special Ingredients (additivi/texture), ognuno solo se acceso (affiliati.py)."""
    query = request.args.get("q", "").strip()
    if not query:
        return jsonify({"errore": "query mancante (?q=...)"}), 400
    # Amazon: solo con AMAZON_TAG + AMAZON_LINK_RICERCA_ATTIVI=1. Special Ingredients:
    # solo con LINK_NEGOZI_ATTIVI=1 (nessun programma di affiliazione trovato, dominio da
    # verificare). Senza link: "url" null e "stores" vuoto.
    _kw_special = ("agar", "xantana", "xanthan", "lecitina", "gellan", "gluco", "calcic",
                   "alginat", "carragenina", "pectina", "maltodestrina", "destrosio", "isomalto",
                   "sferificaz", "gelifica", "addensant", "idrocolloid", "citrato", "transglutaminasi")
    stores = []
    amazon_url = affiliati.amazon_ricerca_url(query)
    if amazon_url:
        stores.append({"store": "Amazon", "url": amazon_url})
    if any(k in query.lower() for k in _kw_special):
        si_url = affiliati.url_negozio("https://www.specialingredients.it/ricerca",
                                       [("controller", "search"), ("s", query)],
                                       "SPECIAL_INGREDIENTS_TAG")
        if si_url:
            stores.append({"store": "Special Ingredients", "url": si_url,
                           "nota": "specializzato in additivi e texture per cucina tecnica"})
    out = {
        "query": query,
        "url": stores[0]["url"] if stores else None,   # retrocompatibile: url singolo = il primo
        "stores": stores,
    }
    if amazon_url:
        out.update(affiliati.campi_trasparenza(request.args.get("lang", "it")))
    if stores:
        out["rel"] = affiliati.REL_LINK_AFFILIATI
    if any(st["store"] != "Amazon" for st in stores) and os.environ.get("SPECIAL_INGREDIENTS_TAG", "").strip():
        out["disclosure"] = "Link affiliati: acquistando tramite questi link supporti Matter senza costi aggiuntivi."
    return jsonify(out)


@bp.route("/v1/lievitazione-meteo", methods=["GET", "POST"])
def lievitazione_meteo():
    """Misura attiva automatica: adatta i tempi di lievitazione al meteo reale.
    GET  ?lat=&lon=&tempo_base=4
    POST {lat, lon, tempo_base}
    Usa Open-Meteo (temp+umidità) + la regola unica temperatura -> tempo (regole_uniche, CTMI 12-32 °C)."""
    if request.method == "POST":
        body = request.json or {}
        lat = body.get("lat"); lon = body.get("lon")
        tempo_base = body.get("tempo_base", 4.0)
        lang = body.get("lang", "it")
    else:
        lat = request.args.get("lat"); lon = request.args.get("lon")
        tempo_base = request.args.get("tempo_base", 4.0)
        lang = request.args.get("lang", "it")
    if lat is None or lon is None:
        return jsonify({"errore": "posizione mancante (lat/lon)"}), 400
    try:
        lat = float(lat); lon = float(lon); tempo_base = float(tempo_base)
    except (TypeError, ValueError):
        return jsonify({"errore": "lat/lon/tempo_base non validi"}), 400
    import math as _math
    # C3 giro 2: validazione PRIMA del modello (NaN, infinito, tempo non positivo -> messaggio, nessun numero)
    if not all(_math.isfinite(x) for x in (lat, lon, tempo_base)) or tempo_base <= 0:
        return jsonify({"errore": "lat/lon devono essere numeri e il tempo base un numero maggiore di zero"}), 400
    try:
        from meteo_lievitazione import adatta_lievitazione
        risultato = adatta_lievitazione(lat, lon, tempo_base_ore=tempo_base, lang=lang)
        if risultato.get("errore"):
            return jsonify(risultato), 503
        return jsonify(risultato)
    except Exception as e:
        import traceback
        return jsonify({"errore": _testo_errore(e)}), 500

@bp.route("/v1/strumenti")
@bp.route("/v1/strumenti/<disciplina>")
def strumenti(disciplina=None):
    """Restituisce gli strumenti di misura per disciplina.
    Ogni strumento ha: nome, misura, target, uso, amazon (link di ricerca o null).
    Nessun prezzo: vietato accanto ai link Amazon senza le API di Amazon.
    "cerca" (testo di ricerca) e' interno e non esce nella risposta."""
    STRUMENTI_DB = {
        "bar": [
            {"nome":"pH-metro da banco","misura":"pH","target":"0-14","uso":"Misura l'acidità reale del cocktail. Un sour equilibrato sta tra pH 3,0 e 3,4 — sotto è aggressivo, sopra è piatto.","cerca":"phmetro digitale professionale"},
            {"nome":"Rifrattometro Brix","misura":"°Brix","target":"0-85°","uso":"Legge lo zucchero disciolto in sciroppi e liquori. Ti dà la dolcezza esatta invece di andare a occhio.","cerca":"rifrattometro brix professionale"},
            {"nome":"Bilancia di precisione 0.1g","misura":"grammi","target":"0-500g","uso":"Pesa acidi, zuccheri e soluzioni con precisione 0,1g. La base per ricette ripetibili al decimo.","cerca":"bilancia precisione 0.1g cocktail"},
            {"nome":"Alcolimetro/ebulliometro","misura":"ABV%","target":"0-100%","uso":"Verifica il grado alcolico finale del drink. Utile per batch e pre-mix dove l'ABV deve essere costante.","cerca":"alcolimetro digitale"},
            {"nome":"Termometro digitale sonda","misura":"°C","target":"-50/+300°C","uso":"Controlla la temperatura di servizio e degli infusi. La T finale di un drink shakerato sta tra -4 e -6°C.","cerca":"termometro digitale sonda cucina"},
            {"nome":"Jigger graduato","misura":"ml","target":"5-60ml","uso":"Dosa i volumi al millilitro. La differenza tra un drink ripetibile e uno che cambia ogni volta.","cerca":"jigger professionale graduato"},
        ],
        "caffe": [
            {"nome":"Rifrattometro TDS caffè (VST/Atago)","misura":"TDS%","target":"1.15-1.55% filtro · 7-12% espresso","uso":"Misura la concentrazione dell'estratto. Filtro ben fatto sta a 1,15-1,55% TDS, espresso a 7-12%.","cerca":"rifrattometro caffe tds"},
            {"nome":"Bilancia barista 0.1g con timer","misura":"grammi + tempo","target":"ratio 1:2-17","uso":"Pesa dose e resa col tempo. La base per un ratio costante (1:2 espresso, 1:16 filtro).","cerca":"bilancia barista timer professionale"},
            {"nome":"Termometro sonda digitale","misura":"°C","target":"90-96°C","uso":"Controlla la temperatura dell'acqua. L'estrazione ideale sta tra 90 e 96°C.","cerca":"termometro sonda caffetteria"},
            {"nome":"Manometro espresso","misura":"bar","target":"9 bar","uso":"Verifica la pressione in erogazione. Lo standard è 9 bar — fuori range l'estrazione cambia.","cerca":"manometro macchina espresso"},
        ],
        "panificazione": [
            {"nome":"pH-metro","misura":"pH","target":"pH madre: 3.7-3.9","uso":"Legge l'acidità della madre. Una madre in forza sta a pH 3,7-3,9: sotto è troppo acida, sopra è debole.","cerca":"phmetro lievito madre"},
            {"nome":"Termometro sonda digitale","misura":"°C","target":"96-98°C interno pane","uso":"Controlla la temperatura dell'impasto e la cottura interna. Il pane è cotto a 96-98°C al cuore.","cerca":"termometro sonda forno pane"},
            {"nome":"Bilancia professionale 1g","misura":"grammi","target":"baker%","uso":"Pesa gli ingredienti in baker's percentage. La precisione fa la differenza sull'idratazione.","cerca":"bilancia professionale panificazione"},
            {"nome":"Igrometro forno","misura":"umidità%","target":"80-90% primi minuti cottura","uso":"Controlla l'umidità in camera. I primi minuti a 80-90% danno crosta e sviluppo giusti.","cerca":"igrometro forno cottura pane"},
            {"nome":"Acidimetro titolabile","misura":"acido lattico%","target":"0.5-2%","uso":"Misura l'acidità totale, non solo il pH. Dice quanto acido c'è davvero da tamponare.","cerca":"kit acidita titolabile vino"},
        ],
        "pasticceria": [
            {"nome":"Termometro digitale sonda","misura":"°C","target":"crema 82-84°C · caramello 160°C","uso":"Controlla creme e zuccheri cotti. Crema inglese a 82-84°C, caramello a 160°C.","cerca":"termometro sonda pasticceria"},
            {"nome":"Bilancia 0.1g","misura":"grammi","target":"precisione fondamentale","uso":"In pasticceria la precisione è tutto: 0,1g cambia la resa di meringhe e gel.","cerca":"bilancia precisione pasticceria"},
            {"nome":"Rifrattometro Brix","misura":"°Brix","target":"sciroppi · confetture ≥65°","uso":"Misura lo zucchero di sciroppi e confetture. Gelificazione sopra i 65° Brix.","cerca":"rifrattometro brix pasticceria"},
            {"nome":"Termometro IR (infrarossi)","misura":"°C","target":"temperaggio cioccolato 28-32°C","uso":"Legge la superficie senza contatto. Fondamentale per il temperaggio (28-32°C).","cerca":"termometro infrarossi cucina professionale"},
        ],
        "gelateria": [
            {"nome":"Termometro sonda digitale","misura":"°C","target":"-10/-12°C servizio · -18°C conservazione","uso":"Controlla la temperatura di servizio e conservazione. Il gelato in vetrina sta a -10/-12°C, in conservazione a -18°C.","cerca":"termometro sonda gelateria professionale"},
            {"nome":"Rifrattometro Brix","misura":"°Brix","target":"POD/PAC mix gelato","uso":"Misura lo zucchero di sciroppi e confetture. Gelificazione sopra i 65° Brix.","cerca":"rifrattometro brix gelateria"},
            {"nome":"Bilancia professionale 1g","misura":"grammi","target":"overrun: peso × volume","uso":"Pesa gli ingredienti per il bilanciamento del mix. Base per calcolare PAC, POD e overrun.","cerca":"bilancia professionale gelateria"},
            {"nome":"Misuratore Aw (attività acqua)","misura":"Aw","target":"<0.85 per sicurezza","uso":"Misura l'acqua libera. Sotto 0,85 il prodotto è sicuro dalla proliferazione.","cerca":"misuratore attivita acqua aw"},
        ],
        "vino": [
            {"nome":"pH-metro da banco","misura":"pH","target":"pH vino 3.0-3.8","uso":"Legge l'acidità del vino. Bianchi freschi a pH 3,0-3,4, rossi 3,4-3,6.","cerca":"phmetro enologico vino"},
            {"nome":"Kit acidità volatile","misura":"g/L acido acetico","target":"<0.6 g/L","uso":"Misura l'acido acetico. Sopra 0,6 g/L il vino sa di aceto: difetto da tenere sotto controllo.","cerca":"kit acidita volatile vino"},
            {"nome":"Rifrattometro mosto","misura":"°Brix/Babo","target":"maturità uva","uso":"Misura gli zuccheri dell'uva. Dice quando l'uva è matura per la vendemmia.","cerca":"rifrattometro mosto uva"},
            {"nome":"Alcoolmetro Gay-Lussac","misura":"ABV%","target":"vino 10-15% vol","uso":"Verifica il grado del vino finito, tipicamente 10-15% vol.","cerca":"alcoolmetro gay lussac vino"},
            {"nome":"Kit SO2 libera/totale","misura":"mg/L","target":"SO2 libera 20-40 mg/L","uso":"Misura l'anidride solforosa. La SO2 libera va tenuta a 20-40 mg/L per proteggere il vino.","cerca":"kit analisi so2 vino"},
        ],
        "birra": [
            {"nome":"Densimetro/areometro","misura":"densità/OG/FG","target":"OG 1.040-1.080","uso":"Misura la densità del mosto. OG prima della fermentazione (1.040-1.080), FG dopo.","cerca":"densimetro birra homebrewing"},
            {"nome":"Rifrattometro birra","misura":"°Brix/Plato","target":"attenuation%","uso":"Legge i gradi Plato. Comodo per controlli veloci durante la cotta.","cerca":"rifrattometro birra professionale"},
            {"nome":"pH-metro digitale","misura":"pH","target":"mash pH 5.2-5.4","uso":"Controlla il pH del mash. La zona giusta è 5,2-5,4 per l'azione degli enzimi.","cerca":"phmetro digitale birra"},
            {"nome":"Termometro sonda","misura":"°C","target":"mash 62-72°C · lagerizzazione 0-2°C","uso":"Governa le soste enzimatiche del mash (62-72°C) e la lagerizzazione.","cerca":"termometro sonda birra homebrewing"},
            {"nome":"Manometro CO2 keg","misura":"bar","target":"carbonatazione 1.5-3 bar","uso":"Regola la carbonatazione in fusto, tra 1,5 e 3 bar secondo lo stile.","cerca":"manometro co2 fusto birra"},
        ],
        "cucina": [
            {"nome":"Termometro sonda digitale","misura":"°C","target":"manzo MR 55-57°C · pollo 74°C","uso":"Controlla la cottura al cuore. Manzo medium-rare 55-57°C, pollo sicuro a 74°C.","cerca":"termometro sonda cucina professionale"},
            {"nome":"pH-metro","misura":"pH","target":"fermentati pH<4.6","uso":"Legge l'acidità dei fermentati. Sotto pH 4,6 il prodotto è sicuro dalla proliferazione batterica.","cerca":"phmetro cucina fermentati"},
            {"nome":"Termometro IR infrarossi","misura":"°C","target":"olio frittura 170-180°C","uso":"Legge la superficie: olio di frittura ideale a 170-180°C.","cerca":"termometro infrarossi cucina"},
            {"nome":"Bilancia precisione 1g","misura":"grammi","target":"dosaggi sale/acido","uso":"Dosaggi esatti di sale e acidi, dove l'occhio sbaglia.","cerca":"bilancia precisione cucina professionale"},
            {"nome":"Rifrattometro Brix","misura":"°Brix","target":"confetture ≥65°","uso":"Misura lo zucchero di sciroppi e confetture. Gelificazione sopra i 65° Brix.","cerca":"rifrattometro brix marmellata"},
        ],
    }

    # i18n: traduce solo i campi utente-facing (nome/misura/target/uso) via cache DB;
    # il link amazon resta invariato. Fallback all'italiano se la traduzione fallisce.
    lang = (request.args.get("lang") or "it").strip().lower()
    if lang not in ("it", "en", "es"):
        lang = "it"
    _campi_tr = ["nome", "misura", "target", "uso"]
    def _tr_lista(lista):
        # Traduzione BATCH: una sola SELECT per tutta la lista (via traduci_molti).
        # GET = solo lettura (revisione 22/12): SEMPRE solo_cache=True, cioè mai una traduzione
        # AI dal vivo e mai una scrittura in cache_traduzioni da una pagina aperta. I testi non
        # ancora in cache restano in italiano. Prima la lista per disciplina traduceva dal vivo
        # (una chiamata AI per testo mancante, senza limitatore, anche per gli anonimi).
        if lang == "it":
            return lista
        from traduzioni import traduci_molti
        testi = [s[k] for s in lista for k in _campi_tr if isinstance(s.get(k), str) and s[k].strip()]
        tmap = traduci_molti(testi, lang, solo_cache=True)
        out = []
        for s in lista:
            d = dict(s)
            for k in _campi_tr:
                v = s.get(k)
                if isinstance(v, str) and v.strip():
                    d[k] = tmap.get(v, v)
            out.append(d)
        return out

    def _con_link(lista):
        # "amazon": ricerca Amazon solo con AMAZON_TAG + AMAZON_LINK_RICERCA_ATTIVI=1, altrimenti null
        out = []
        for st in lista:
            d = {k: v for k, v in st.items() if k != "cerca"}
            d["amazon"] = affiliati.amazon_ricerca_url(st.get("cerca", ""))
            out.append(d)
        return out

    def _risposta(corpo, liste):
        if any(st.get("amazon") for l in liste for st in l):
            corpo.update(affiliati.campi_trasparenza(lang))
        return jsonify(corpo)

    if disciplina:
        disc_norm = disciplina.lower().replace("caffetteria","caffe")
        strumenti_disc = _con_link(STRUMENTI_DB.get(disc_norm, []))
        # GET = solo lettura (revisione 22/12): solo cache, mai traduzione AI dal vivo
        lista = _tr_lista(strumenti_disc)
        return _risposta({"disciplina":disciplina,"strumenti":lista}, [lista])

    # Tutti
    tutti = {k: _con_link(v) for k, v in STRUMENTI_DB.items()}
    if lang != "it":
        # solo cache: i testi mancanti restano in italiano
        tutti = {k: _tr_lista(v) for k, v in tutti.items()}
    return _risposta({"strumenti":tutti}, list(tutti.values()))

@bp.route("/v1/stt", methods=["POST"])
def stt():
    """Trascrizione audio via OpenAI Whisper (AI Gateway route_stt).
    Accetta audio WebM/MP4/WAV/M4A da browser.
    Pro-only: il barman parla al banco, l app trascrive e risponde."""
    # Revisione interna #879, secondo giro (P1, classe «risorse illimitate da un input dell'utente»): il corpo si
    # controlla dall'intestazione PRIMA di leggerlo e il file si legge al massimo fino a MAX_BYTE_AUDIO.
    from preparazione_foto import corpo_troppo_grande
    if corpo_troppo_grande(MAX_CORPO_AUDIO):
        return _risposta_audio_troppo_grande()
    token = request.headers.get("X-Token","") or (request.json or {}).get("token","")
    user_id = _utente_da_token(token)
    if not user_id:
        return jsonify({"errore":"autenticazione richiesta"}), 401
    # verifica piano pro
    if DATABASE_URL:
        conn_p = None
        try:
            import psycopg2
            conn_p = _get_conn()
            cur_p = conn_p.cursor()
            cur_p.execute("SELECT piano FROM utenti WHERE id=%s", (user_id,))
            row_p = cur_p.fetchone()
            cur_p.close()
            if not row_p or row_p[0] != "pro":
                return jsonify({"errore":"Whisper è disponibile nel piano Pro"}), 403
        except Exception:
            # fail-closed: se il check piano non gira (DB giù), NON concedere la feature Pro gratis
            return jsonify({"errore":"verifica piano non disponibile, riprova"}), 503
        finally:
            if conn_p is not None:
                _release_conn(conn_p)
    if "audio" not in request.files:
        return jsonify({"errore":"file audio mancante"}), 400
    audio_file = request.files["audio"]
    audio_bytes = audio_file.read(MAX_BYTE_AUDIO + 1)
    if len(audio_bytes) > MAX_BYTE_AUDIO:
        return _risposta_audio_troppo_grande()
    lang = request.args.get("lang","it")
    try:
        import ai_gateway as GW
        testo = GW.route_stt(audio_bytes, filename=audio_file.filename or "audio.webm", language=lang)
        if not testo:
            return jsonify({"errore":"trascrizione vuota"}), 422
        return jsonify({"trascrizione":testo,"lang":lang})
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)}), 500

# Revisione interna #879, secondo giro (P1): tetto dell'audio caricato = limite dei file della trascrizione OpenAI
# (guida «Speech to text» di developers.openai.com: «File uploads are currently limited to 25 MB»; qui 25 000 000 byte,
# la lettura più stretta). La DURATA non si misura (servirebbe decodificare l'audio): la limita il peso (limite
# dichiarato). Il corpo intero: il file più 1 MiB di campi e intestazioni del multipart.
MAX_BYTE_AUDIO = 25_000_000
MAX_CORPO_AUDIO = MAX_BYTE_AUDIO + 1024 * 1024
_AUDIO_TROPPO_GRANDE = {
    "it": "L'audio è troppo lungo o pesante: registra un messaggio più breve.",
    "en": "The audio is too long or too large: record a shorter message.",
    "es": "El audio es demasiado largo o pesado: graba un mensaje más breve.",
}


def _risposta_audio_troppo_grande():
    lang = request.args.get("lang", "it")
    lang = lang if lang in _AUDIO_TROPPO_GRANDE else "it"
    return jsonify({"errore": _AUDIO_TROPPO_GRANDE[lang], "codice": "audio_troppo_grande", "lang": lang}), 413


# PR chat-foto-scatta, giro di correzione 02/01 (P2-3): 503 quando il controllo del piano non gira (database giù).
# La foto non è stata né conteggiata né analizzata: si può riprovare.
_VERIFICA_PIANO_NON_DISPONIBILE = {
    "it": "Non riesco a verificare il tuo piano in questo momento: la foto non è stata analizzata né conteggiata. "
          "Riprova tra poco.",
    "en": "I can't check your plan right now: the photo was not analysed or counted. Try again shortly.",
    "es": "No puedo comprobar tu plan en este momento: la foto no se ha analizado ni contado. "
          "Inténtalo de nuevo en un rato.",
}


@bp.route("/v1/vision", methods=["POST"])
def vision():
    """«Analisi foto» di chat e Causa: foto di schede tecniche, etichette, piatti. Pro-only.
    PR chat-seguito-877 (decisione del titolare: GPT fuori da tutto ciò che parla all'utente; P2-1 della verifica
    finale #877): il testo che l'utente legge lo scrive SOLO Claude (ai_gateway.route_analisi_foto: Sonnet per il
    Pro → Haiku), con le regole di sicurezza della chat (ai.istruzioni_analisi_foto). Se nessuno dei due risponde:
    errore onesto col codice di riferimento (503) e avviso al titolare. Prima: testo libero di gpt-4o-mini.
    Revisione interna #879, secondo giro (P1): ordine dei controlli = dimensione del corpo (dall'intestazione, senza
    leggerlo) → accesso e piano → file letto al massimo fino a MAX_BYTE_CARICATI → limite giornaliero → SOLO ALLORA
    la decodifica della foto (preparazione_foto, tetto in pixel dall'intestazione). Nessuna analisi fornita (foto non
    valida, fornitore che fallisce) = la foto non conta nel limite (rimborso, come la quota della chat)."""
    from preparazione_foto import (FotoNonValida, MAX_CORPO_UNA_FOTO, controlla_byte, corpo_troppo_grande,
                                   leggi_file_limitato, prepara_foto)
    lang = request.args.get("lang", "it")
    lang = lang if lang in ("it", "en", "es") else "it"
    if corpo_troppo_grande(MAX_CORPO_UNA_FOTO):
        return _risposta_foto_non_valida(FotoNonValida("troppo_grande", peso=True), lang)
    token = request.headers.get("X-Token","") or (request.json or {}).get("token","")
    user_id = _utente_da_token(token)
    if not user_id:
        return jsonify({"errore":"autenticazione richiesta"}), 401
    if DATABASE_URL:
        conn_v = None
        try:
            import psycopg2
            conn_v = _get_conn()
            cur_v = conn_v.cursor()
            cur_v.execute("SELECT piano FROM utenti WHERE id=%s", (user_id,))
            row_v = cur_v.fetchone()
            cur_v.close()
            if not row_v or row_v[0] != "pro":
                return jsonify({"errore":"Vision è disponibile nel piano Pro"}), 403
        except Exception:
            # fail-closed: se il check piano non gira (DB giù), NON concedere la feature Pro gratis.
            # PR chat-foto-scatta, giro di correzione 02/01 (P2-3): la chat mostra questo messaggio così com'è
            # anche in EN/ES, quindi è tradotto come gli altri 503 dell'Analisi foto.
            return jsonify({"errore": _VERIFICA_PIANO_NON_DISPONIBILE[lang],
                            "codice": "verifica_piano_non_disponibile"}), 503
        finally:
            if conn_v is not None:
                _release_conn(conn_v)
    if "immagine" not in request.files:
        return jsonify({"errore":"immagine mancante"}), 400
    img_file = request.files["immagine"]
    # file letto al massimo fino a MAX_BYTE_CARICATI (+1 per sapere che è oltre), mai intero in memoria; vuoto o
    # troppo pesante = errore dell'UTENTE prima del limite giornaliero (non conta) e prima di ogni decodifica
    try:
        img_bytes = leggi_file_limitato(img_file)
        controlla_byte(img_bytes)
    except FotoNonValida as fe:
        return _risposta_foto_non_valida(fe, lang)
    # Revisione interna #879 (P2-6): limite giornaliero per persona, DECISIONE DEL TITOLARE 29/12: LIMITE_FOTO_AL_GIORNO
    # foto al giorno per abbonato. Contatore atomico in locale_limiti (lo stesso UPSERT dei limiti HACCP, limite dentro
    # l'istruzione), consumato PRIMA della decodifica (secondo giro, P1: la preparazione non gira oltre il limite) e
    # rimborsato se non arriva nessuna analisi. Senza database (sviluppo, test) il limite non gira, come il piano.
    finestra_foto = None
    if DATABASE_URL:
        conn_l = None
        try:
            conn_l = _get_conn()
            cur_l = conn_l.cursor()
            consentita, attesa = consuma_foto_del_giorno(cur_l, user_id)
            conn_l.commit()
            cur_l.close()
        except Exception as e_l:
            print(f"[VISION] limite giornaliero non verificabile ({type(e_l).__name__}): rifiuto", flush=True)
            try:
                conn_l.rollback()
            except Exception:
                pass
            # fail-closed come il controllo del piano: senza contatore la foto non parte
            return jsonify({"errore": _LIMITE_FOTO_NON_VERIFICABILE[lang], "lang": lang}), 503
        finally:
            if conn_l is not None:
                _release_conn(conn_l)
        if not consentita:
            return jsonify({"errore": messaggio_limite_foto(lang, attesa),
                            "codice": "limite_foto_giornaliero", "limite": LIMITE_FOTO_AL_GIORNO,
                            "riprova_tra_secondi": int(attesa or 0), "lang": lang}), 429
        finestra_foto = attesa         # consentita: consuma_foto_del_giorno restituisce la finestra consumata

    def _non_conteggiata(messaggio):
        """Nessuna analisi fornita: la foto esce dal conteggio di oggi (rimborso best-effort, come la quota della
        chat); la frase «non è stata conteggiata» si dice solo se il rimborso è riuscito."""
        if finestra_foto is not None and rimborsa_foto_del_giorno(user_id, finestra_foto):
            return messaggio + " " + _FOTO_NON_CONTEGGIATA[lang], True
        return messaggio, False

    try:
        img_bytes, media_type = prepara_foto(img_bytes)
    except FotoNonValida as fe:
        return _risposta_foto_non_valida(fe, lang, _non_conteggiata)
    except Exception as e_p:
        # Seguito #879 (P2-2 della verifica ver879f): un errore NOSTRO nella preparazione (ErroreInternoFoto dalla
        # ricompressione, o qualsiasi altra eccezione) non è più un 500 con la foto consumata: come l'eccezione
        # dell'analisi qui sotto, tipo nel log, avviso al titolare col suo codice (che l'utente legge), foto
        # rimborsata. Mai il testo dell'eccezione né la foto.
        _tipo_p = getattr(e_p, "tipo", None) or type(e_p).__name__
        print(f"[VISION] preparazione della foto fallita: {_tipo_p}", flush=True)
        _rif = GW.avvisa_titolare(GW.AVVISO_FOTO_ERRORE_INTERNO,
                                  f"/v1/vision: preparazione della foto, eccezione {_tipo_p}") or ""
        _msg, _rimb = _non_conteggiata(_FOTO_ERRORE_INTERNO[lang]
                                       + (" " + _CODICE_RIF_FOTO[lang] + _rif if _rif else ""))
        return jsonify({"errore": _msg, "codice": "foto_errore_interno", "rif": _rif, "foto_rimborsata": _rimb,
                        "lang": lang}), 503
    # lingua della risposta: anche lo spagnolo arriva alle istruzioni (prima ricadeva nell'inglese)
    import ai as _AI
    _esito_v = {}
    try:
        risposta = GW.route_analisi_foto(img_bytes, _AI.istruzioni_analisi_foto(lang),
                                         _AI.RICHIESTA_ANALISI_FOTO[lang], media_type=media_type,
                                         modello=GW._MODEL_SONNET, esito=_esito_v)
    except FotoNonValida as fe:
        return _risposta_foto_non_valida(fe, lang, _non_conteggiata)
    except Exception as e_v:
        # Revisione interna #879 (P2-3): l'eccezione non si inghiotte. Il tipo va nel log e il titolare riceve
        # l'avviso col suo codice (che l'utente legge nel messaggio): un difetto del percorso della foto non resta
        # muto. Mai il testo dell'eccezione né la foto.
        print(f"[VISION] analisi foto fallita: {type(e_v).__name__}", flush=True)
        _esito_v = {"ai_non_disponibile": True,
                    "rif_avviso": GW.avvisa_titolare(GW.AVVISO_FOTO_ERRORE_INTERNO,
                                                     f"/v1/vision: eccezione {type(e_v).__name__}")}
        risposta = None
    if _esito_v.get("foto_rifiutata"):
        # l'API ha rifiutato con 400 una foto già controllata: lo si dice così, non «servizio non disponibile»
        _rif = _esito_v.get("rif_avviso") or ""
        _msg, _rimb = _non_conteggiata(_FOTO_RIFIUTATA[lang] + (" " + _CODICE_RIF_FOTO[lang] + _rif if _rif else ""))
        return jsonify({"errore": _msg, "codice": "foto_rifiutata", "rif": _rif, "foto_rimborsata": _rimb,
                        "lang": lang}), 422
    if GW.testo_senza_contenuto(risposta):
        # errore onesto della chat (codice di riferimento; il dettaglio solo nel log protetto, senza la foto)
        from routes.chat import messaggio_onesto_senza_risposta
        _d = messaggio_onesto_senza_risposta(_esito_v, lang, "/v1/vision: nessuna analisi della foto")
        _msg, _rimb = _non_conteggiata(_d["messaggio"])
        return jsonify({"errore": _msg, "codice": _d["codice"], "rif": _d["rif"], "foto_rimborsata": _rimb,
                        "lang": lang}), 503
    return jsonify({"analisi": risposta, "lang": lang})


# Revisione interna #879 (P2-6): limite giornaliero dell'Analisi foto per persona. DECISIONE DEL TITOLARE 29/12: 30
# foto al giorno per abbonato (Sonnet fino a circa $0,02 a foto, stima della revisione interna: 30 × 0,02 = $0,60 al
# giorno al massimo per persona). Finestra fissa di un giorno (24 h allineate a UTC): il contatore si azzera a
# mezzanotte UTC (01:00 in Italia d'inverno). Chiave «foto:<id account>» in locale_limiti, cancellata con l'account
# (cancellazione_account). Secondo giro: una foto senza analisi (non valida, fornitore che fallisce) si rimborsa.
LIMITE_FOTO_AL_GIORNO = 30
FINESTRA_FOTO_SECONDI = 86400
CHIAVE_LIMITE_FOTO = "foto:"
_SQL_CONSUMA_FOTO = """
    INSERT INTO locale_limiti AS l (chiave, finestra, conteggio)
    VALUES (%(k)s, to_timestamp(floor(extract(epoch FROM now()) / %(f)s) * %(f)s), 1)
    ON CONFLICT (chiave, finestra) DO UPDATE SET conteggio = l.conteggio + 1
        WHERE l.conteggio + 1 <= %(lim)s
    RETURNING l.finestra"""
_SQL_ATTESA_FOTO = "SELECT GREATEST(1, CEIL(%(f)s - mod(extract(epoch FROM now())::numeric, %(f)s)))::int"
# rimborso: la STESSA finestra consumata (anche se nel frattempo è passata la mezzanotte UTC), mai sotto zero
_SQL_RIMBORSA_FOTO = """
    UPDATE locale_limiti SET conteggio = conteggio - 1
     WHERE chiave = %(k)s AND finestra = %(fin)s AND conteggio > 0"""
# Secondo giro (P2): «fra circa 1 ore / 1 hours / unas 1 horas» → singolare e plurale nelle tre lingue.
_LIMITE_FOTO_SUPERATO = {
    "it": "Hai usato le {n} analisi foto di oggi: il conteggio si azzera fra circa {fra}.",
    "en": "You have used today's {n} photo analyses: the count resets in about {fra}.",
    "es": "Has usado los {n} análisis de foto de hoy: el contador se reinicia en {fra}.",
}
_FRA_ORE = {"it": ("1 ora", "{ore} ore"), "en": ("1 hour", "{ore} hours"),
            "es": ("aproximadamente 1 hora", "unas {ore} horas")}
_LIMITE_FOTO_NON_VERIFICABILE = {
    "it": "Non riesco a verificare il limite giornaliero delle foto: riprova fra poco.",
    "en": "I can't check the daily photo limit right now: try again shortly.",
    "es": "No puedo comprobar el límite diario de fotos: inténtalo de nuevo en un momento.",
}
_FOTO_RIFIUTATA = {
    "it": "Non sono riuscito a leggere questa foto: riprova con un'altra foto in JPEG o PNG.",
    "en": "I couldn't read this photo: try again with another photo in JPEG or PNG.",
    "es": "No he podido leer esta foto: inténtalo con otra foto en JPEG o PNG.",
}
# Seguito #879 (P2-2): errore nostro nella preparazione della foto (preparazione_foto.ErroreInternoFoto): non è colpa
# della foto né un servizio giù; il codice di riferimento segue nel messaggio.
_FOTO_ERRORE_INTERNO = {
    "it": "Non sono riuscito a preparare questa foto per un errore nostro: riprova più tardi.",
    "en": "I couldn't prepare this photo because of an error on our side: try again later.",
    "es": "No he podido preparar esta foto por un error nuestro: inténtalo más tarde.",
}
_FOTO_NON_CONTEGGIATA = {
    "it": "Questa foto non è stata conteggiata nelle analisi di oggi.",
    "en": "This photo was not counted in today's analyses.",
    "es": "Esta foto no se ha contado en los análisis de hoy.",
}
_CODICE_RIF_FOTO = {"it": "Codice di riferimento: ", "en": "Reference code: ", "es": "Código de referencia: "}


def messaggio_limite_foto(lang, attesa_secondi):
    """Messaggio del 429 con le ore che mancano all'azzeramento, arrotondate per eccesso (almeno 1), al singolare
    o al plurale."""
    lang = lang if lang in _LIMITE_FOTO_SUPERATO else "it"
    ore = max(1, -(-int(attesa_secondi or 0) // 3600))
    uno, molti = _FRA_ORE[lang]
    return _LIMITE_FOTO_SUPERATO[lang].format(n=LIMITE_FOTO_AL_GIORNO, fra=uno if ore == 1 else molti.format(ore=ore))


def _risposta_foto_non_valida(fe, lang, non_conteggiata=None):
    """Errore dell'UTENTE sulla foto (preparazione_foto.FotoNonValida): messaggio onesto nella sua lingua, niente
    avviso al titolare, niente Sentry. 413 se il file o il corpo superano il peso massimo, 400 negli altri casi.
    `non_conteggiata`: rimborso del limite giornaliero (se la foto era già stata contata)."""
    msg, rimb = fe.messaggio(lang), False
    if non_conteggiata is not None:
        msg, rimb = non_conteggiata(msg)
    # terzo giro (P1, tempo di CPU): decodifiche occupate oltre l'attesa massima → 503 (fe.stato), foto rimborsata
    stato = getattr(fe, "stato", None) or (413 if fe.codice == "troppo_grande" and getattr(fe, "peso", False) else 400)
    return jsonify({"errore": msg, "codice": "foto_" + fe.codice, "foto_rimborsata": rimb, "lang": lang}), stato


def consuma_foto_del_giorno(cur, user_id):
    """Un'unica istruzione atomica (UPSERT con il limite dentro, come routes.persone_locale._consuma): richieste
    simultanee non superano il limite. (True, finestra consumata) se la foto è consentita (contatore +1; la finestra
    serve al rimborso); (False, secondi che mancano alla fine della finestra) oltre il limite, contatore invariato."""
    cur.execute(_SQL_CONSUMA_FOTO, {"k": CHIAVE_LIMITE_FOTO + str(int(user_id)), "f": FINESTRA_FOTO_SECONDI,
                                    "lim": LIMITE_FOTO_AL_GIORNO})
    riga = cur.fetchone()
    if riga is not None:
        return True, riga[0]
    cur.execute(_SQL_ATTESA_FOTO, {"f": FINESTRA_FOTO_SECONDI})
    return False, cur.fetchone()[0]


def rimborsa_foto_del_giorno(user_id, finestra):
    """Secondo giro della revisione interna #879 (decisione dello sviluppo coerente con quella già presa per la
    chat, che rimborsa la quota quando non arriva nessuna risposta vera): una foto per cui NON è arrivata nessuna
    analisi (foto non valida, fornitore che fallisce o rifiuta) esce dal conteggio della finestra in cui era stata
    contata. Best-effort con la sua connessione: un rimborso fallito non rompe la risposta. True se il contatore è
    sceso di uno."""
    if not DATABASE_URL or finestra is None:
        return False
    conn_r = None
    try:
        conn_r = _get_conn()
        cur_r = conn_r.cursor()
        cur_r.execute(_SQL_RIMBORSA_FOTO, {"k": CHIAVE_LIMITE_FOTO + str(int(user_id)), "fin": finestra})
        fatto = cur_r.rowcount == 1
        conn_r.commit()
        cur_r.close()
        return fatto
    except Exception as e_r:
        print(f"[VISION] rimborso del limite foto non riuscito ({type(e_r).__name__})", flush=True)
        try:
            conn_r.rollback()
        except Exception:
            pass
        return False
    finally:
        if conn_r is not None:
            _release_conn(conn_r)

@bp.route("/v1/composti/<ingrediente>")
def composti_ingrediente(ingrediente):
    """FL4 — Composti aromatici di un ingrediente da PubChem NIH (pubblico dominio).
    Restituisce i composti volatili con profilo aromatico."""
    import unicodedata
    def _norm(s):
        s = s.lower().strip()
        s = unicodedata.normalize("NFD", s)
        s = "".join(c for c in s if unicodedata.category(c) != "Mn")
        return s.replace(" ","_").replace("-","_")

    ALIAS_IT = {
        "limone":"lemon","lime":"lime","arancia":"orange_peel","arancia_dolce":"sweet_orange",
        "pompelmo":"grapefruit","bergamotto":"bergamot","mandarino":"mandarin",
        "yuzu":"yuzu","cedro":"citrus","agrumi":"citrus",
        "aglio":"garlic","cipolla":"onion","scalogno":"shallot","porro":"leek",
        "burro":"butter","panna":"cream","latte":"milk","uova":"egg","uovo":"egg",
        "vaniglia":"vanilla","caffe":"coffee","caffè":"coffee","espresso":"coffee",
        "menta":"peppermint","menta piperita":"peppermint","menta verde":"spearmint",
        "basilico":"basil","timo":"thyme","origano":"oregano","rosmarino":"rosemary",
        "salvia":"sage","finocchio":"fennel","aneto":"dill","coriandolo":"coriander",
        "prezzemolo":"parsley","erba cipollina":"chive","maggiorana":"marjoram",
        "lavanda":"lavender","dragoncello":"tarragon","menta romana":"spearmint",
        "cannella":"cinnamon","garofano":"clove","noce moscata":"nutmeg",
        "zenzero":"ginger","pepe nero":"black_pepper","pepe":"black_pepper",
        "cardamomo":"cardamom","cumino":"cumin","curcuma":"turmeric",
        "zafferano":"saffron","anice":"anise","anice stellato":"star_anise",
        "fieno greco":"fenugreek","paprika":"paprika","peperoncino":"chili",
        "senape":"mustard","rafano":"horseradish","wasabi":"wasabi",
        "nocciola tostata":"roasted_hazelnut","nocciola":"hazelnut",
        "mandorla":"almond","noce":"walnut","pistacchio":"pistachio",
        "cocco":"coconut","arachide":"peanut","sesamo":"sesame","pino":"pine",
        "cioccolato":"chocolate","cacao":"cocoa","cioccolato fondente":"dark_chocolate",
        "cioccolato al latte":"chocolate",
        "lampone":"raspberry","fragola":"strawberry","mela":"apple","mela verde":"apple",
        "pera":"pear","banana":"banana","ananas":"pineapple","mango":"mango",
        "pesca":"peach","albicocca":"apricot","prugna":"plum","susina":"plum",
        "ciliegia":"cherry","uva":"grape","fico":"fig","melograno":"pomegranate",
        "melone":"melon","anguria":"watermelon","kiwi":"kiwi","papaya":"papaya",
        "mirtillo":"blueberry","ribes nero":"black_currant","ribes rosso":"red_currant",
        "mora":"blackberry","uva spina":"gooseberry","sambuco":"elderberry",
        "pomodoro":"tomato","cetriolo":"cucumber","carota":"carrot",
        "sedano":"celery","patata":"potato","patata dolce":"sweet_potato",
        "barbabietola":"beet","ravanello":"radish","carciofo":"artichoke",
        "asparago":"asparagus","peperone":"bell_pepper","melanzana":"eggplant",
        "zucchina":"zucchini","zucca":"pumpkin","spinaci":"spinach",
        "cavolo":"cabbage","cavolfiore":"cauliflower","broccoli":"broccoli",
        "mais":"corn","piselli":"pea","funghi":"mushroom","tartufo":"truffle",
        "funghi porcini":"mushroom","fungo":"mushroom",
        "vino":"wine","vino bianco":"white_wine","vino rosso":"red_wine",
        "champagne":"champagne","prosecco":"wine","spumante":"wine",
        "birra":"beer","birra ipa":"beer_ipa","birra weizen":"beer_weizen",
        "birra lager":"beer_lager","birra stout":"stout","birra porter":"porter",
        "whiskey":"whiskey","whisky":"scotch_whisky","bourbon":"bourbon",
        "rum":"rum","gin":"gin","vodka":"vodka","tequila":"tequila",
        "cognac":"cognac","brandy":"brandy","mezcal":"mezcal",
        "grappa":"grappa","sherry":"sherry","porto":"port",
        "aceto":"vinegar","aceto balsamico":"vinegar","salsa di soia":"soy_sauce",
        "miso":"miso","kimchi":"kimchi","crauti":"sauerkraut","kefir":"kefir",
        "yogurt":"yogurt","yogurt greco":"yogurt",
        "parmigiano":"parmesan","parmigiano reggiano":"parmesan",
        "cheddar":"cheddar","brie":"brie","camembert":"camembert",
        "mozzarella":"mozzarella","ricotta":"ricotta","grana":"parmesan",
        "formaggio capra":"goat_cheese","gorgonzola":"blue_cheese",
        "roquefort":"blue_cheese","formaggio erborinato":"blue_cheese",
        "pane":"bread","pane di segale":"rye_bread","pasta madre":"sourdough",
        "lievito madre":"sourdough","lievito":"yeast","malto":"malt",
        "luppolo":"hops","orzo":"barley","frumento":"wheat",
        "manzo":"beef","maiale":"pork","pollo":"chicken","agnello":"lamb",
        "anatra":"duck","tacchino":"turkey","pancetta":"bacon","prosciutto":"ham",
        "salsiccia":"sausage","carne arrosto":"roasted_meat","brodo":"broth",
        "salmone":"salmon","tonno":"tuna","merluzzo":"cod","acciuga":"anchovy",
        "gamberetto":"shrimp","ostrica":"oyster","vongola":"clam",
        "calamaro":"squid","anguilla":"eel","pesce":"fish",
        "olio oliva":"olive_oil","olio di oliva":"olive_oil","olio":"olive_oil",
        "strutto":"lard","grasso":"fat","miele":"honey","sciroppo acero":"maple_syrup",
        "caramello":"caramel","zucchero":"sugar","sale":"salt",
        "the verde":"green_tea","tè verde":"green_tea",
        "the nero":"black_tea","tè nero":"black_tea",
        "the":"black_tea","tè":"black_tea","matcha":"matcha",
        "camomilla":"chamomile","rosa":"rose","gelsomino":"jasmine",
        "ginepro":"juniper","rabarbaro":"rhubarb",
        "popcorn":"popcorn","patatine":"potato_chip",
        "affumicato":"smoked_food","carne affumicata":"smoked_meat",
    }

    ing_lower = ingrediente.lower().strip()
    ing_norm = _norm(ingrediente)
    ahn_name = ALIAS_IT.get(ing_lower) or ALIAS_IT.get(ing_norm.replace("_"," ")) or ing_norm

    try:
        conn = _get_conn()
        conn.autocommit = True
        cur = conn.cursor()

        # Cerca composti PubChem collegati a questo ingrediente
        ahn_ids = [
            f"ahn_{ahn_name}",
            f"ahn_{ahn_name.replace('_',' ')}",
            f"ahn_{ahn_name.replace(' ','_')}",
        ]
        cur.execute('''
            SELECT DISTINCT n.id, n.name, n.data
            FROM nodes n
            JOIN edges e ON e.to_id = n.id
            WHERE e.from_id IN %s
            AND e.relation = 'contiene_composto'
            AND n.id LIKE 'pub_%%'
            ORDER BY n.name
            LIMIT 15
        ''', (tuple(ahn_ids),))

        rows = cur.fetchall()

        # Fallback fuzzy
        if not rows:
            cur.execute('''
                SELECT DISTINCT n.id, n.name, n.data
                FROM nodes n
                JOIN edges e ON e.to_id = n.id
                JOIN nodes ing ON e.from_id = ing.id
                WHERE ing.name ILIKE %s
                AND e.relation = \'contiene_composto\'
                AND n.id LIKE \'pub_%%\'
                ORDER BY n.name LIMIT 10
            ''', (f"%{ahn_name.replace('_',' ')}%",))
            rows = cur.fetchall()

        composti = []
        for row in rows:
            nid, nome, data = row
            d = data if isinstance(data, dict) else {}
            _nome_pulito = nome.replace("_"," ")
            composti.append({
                "nome": _nome_pulito,
                "aroma": d.get("aroma",""),
                "formula": d.get("formula",""),
                "pubchem_cid": d.get("pubchem_cid",""),
                # CID verificato su PubChem (solo stato "risolto"): "" se non verificato
                "cid_verificato": _CID_VERIF.get(_nome_pulito.strip().lower(), ""),
                "fonte": "PubChem NIH"
            })

        return jsonify({
            "ingrediente": ingrediente,
            "composti": composti,
            "nota": "Composti aromatici volatili principali — PubChem NIH (pubblico dominio)",
            "count": len(composti)
        })
    except Exception as e:
        try: _release_conn(conn)
        except Exception as _rel_err:
            print(f"[API _release_conn] rilascio connessione fallito: {_rel_err}", flush=True)
        return jsonify({"errore": _testo_errore(e), "composti": []}), 500



@bp.route("/v1/preparazione/<nome>")
def preparazione_per_nome(nome):
    """Apre una PREPARAZIONE (cocktail/piatto) per NOME: la ricetta vera.
    Serve a non far cadere la ricerca di un cocktail ('Negroni','Margarita') su un
    nodo-ingrediente vuoto omonimo. Ritorna la ricetta col tier migliore
    (ric-iba/ric-cls/ric-gen prima di ric-fig). SOLA LETTURA."""
    from flask import jsonify
    import json as _j
    from db import carica_grafo
    db = carica_grafo()
    try:
        from routes.misc import _varianti_nome
    except Exception:
        _varianti_nome = lambda x: [x]
    COLS = ["id","nome","disciplina","descrizione","ingredienti","procedimento",
            "punto_critico","numeri","fenomeni","abbinamenti","difficolta",
            "tempo_prep","tempo_cottura","porzioni"]
    SEL = "SELECT " + ",".join(COLS) + " FROM ricette"
    def _tier(rid):
        rid = rid or ""
        for i,t in enumerate(["ric-iba","ric-cls","ric-gen"]):
            if rid.startswith(t): return i
        return 9
    def _parse(v):
        if v is None: return None
        if isinstance(v,(list,dict)): return v
        try: return _j.loads(v)
        except: return v
    try:
        varianti = [v.lower() for v in _varianti_nome(nome)]
        _ph = ",".join("%s" for _ in varianti)
        rows = db.execute(SEL + " WHERE LOWER(nome) IN (" + _ph + ")", tuple(varianti))
        cand = [ (dict(r) if hasattr(r,"keys") else dict(zip(COLS,r))) for r in rows ]
        _match = "esatto"
        if not cand:
            _match = "parziale"
            rows = db.execute(SEL + " WHERE LOWER(nome) LIKE %s LIMIT 10", ("%"+nome.lower()+"%",))
            cand = [ (dict(r) if hasattr(r,"keys") else dict(zip(COLS,r))) for r in rows ]
        if not cand:
            return jsonify({"trovato": False, "nome": nome}), 404
        cand.sort(key=lambda r: _tier(r.get("id","")))
        r = cand[0]
        return jsonify({
            "trovato": True, "match": _match,
            "id": r.get("id"), "nome": r.get("nome","") or "", "disciplina": r.get("disciplina","") or "",
            "descrizione": r.get("descrizione","") or "",
            "ingredienti": _parse(r.get("ingredienti")) or [],
            "procedimento": _parse(r.get("procedimento")) or [],
            "punto_critico": r.get("punto_critico","") or "",
            "numeri": _parse(r.get("numeri")) or [],
            "fenomeni": _parse(r.get("fenomeni")) or [],
            "abbinamenti": _parse(r.get("abbinamenti")) or {},
            "difficolta": r.get("difficolta","") or "",
            "tempo_prep": r.get("tempo_prep","") or "",
            "tempo_cottura": r.get("tempo_cottura","") or "",
            "porzioni": r.get("porzioni","") or "",
        })
    except Exception as e:
        return jsonify({"trovato": False, "errore": _testo_errore(e)}), 500


@bp.route("/v1/ricette")
def api_ricette_list():
    """Lista ricette ancorate ai fenomeni. ?disc=bar&lang=it"""
    import json as _j
    from db import carica_grafo
    disc = request.args.get("disc","")
    lang = request.args.get("lang","it")
    fenomeno = request.args.get("fenomeno","").strip()
    db = carica_grafo()
    SEL = "SELECT id,nome,disciplina,descrizione,ingredienti,fenomeni,tecniche,numeri,punto_critico,abbinamenti,vino_birra,scheda_en,scheda_es,procedimento,immagine,immagine_autore,immagine_url_fonte,tempo_prep,tempo_cottura,difficolta,porzioni,applicazioni,twist_di,nome_en,nome_es,procedimento_en,procedimento_es,applicazioni_en,applicazioni_es,punto_critico_en,punto_critico_es,esperimento,limite,esperimento_en,esperimento_es,limite_en,limite_es,twist,twist_en,twist_es FROM ricette"
    COLS = ["id","nome","disciplina","descrizione","ingredienti","fenomeni","tecniche","numeri","punto_critico","abbinamenti","vino_birra","scheda_en","scheda_es","procedimento","immagine","immagine_autore","immagine_url_fonte","tempo_prep","tempo_cottura","difficolta","porzioni","applicazioni","twist_di","nome_en","nome_es","procedimento_en","procedimento_es","applicazioni_en","applicazioni_es","punto_critico_en","punto_critico_es","esperimento","limite","esperimento_en","esperimento_es","limite_en","limite_es","twist","twist_en","twist_es"]
    try:
        from flask import request as _rq
        solo_pubb = _rq.args.get("solo_pubbliche") == "1"
        _wp = " AND pubblica=TRUE" if solo_pubb else ""
        _wp_solo = " WHERE pubblica=TRUE" if solo_pubb else ""
        if disc:
            rows = db.execute(SEL + " WHERE disciplina=%s" + _wp + " ORDER BY nome", (disc,))
        else:
            rows = db.execute(SEL + _wp_solo + " ORDER BY disciplina,nome")
        result=[]
        def _parse(v):
            if v is None: return None
            if isinstance(v,(list,dict)): return v
            try: return _j.loads(v)
            except: return v
        for row in rows:
            r = dict(row) if hasattr(row,"keys") else dict(zip(COLS, row))
            desc = r.get("descrizione") or ""
            if lang=="en" and r.get("scheda_en"): desc=r["scheda_en"]
            elif lang=="es" and r.get("scheda_es"): desc=r["scheda_es"]
            vb = _parse(r.get("vino_birra")) or {}
            # arricchisci con link negozi estratti dal testo: SOLO con LINK_NEGOZI_ATTIVI
            # (prima uscivano sempre, senza guardare nessuna bandiera)
            if isinstance(vb, dict) and vb and affiliati.negozi_attivi():
                vb_arricchito = dict(vb)
                if vb.get("vino"):
                    nome_v = _estrai_nome_bevanda(vb["vino"])
                    if nome_v:
                        vb_arricchito["vino_links"] = _link_vino_birra(nome_v, "vino")
                        vb_arricchito["vino_query"] = nome_v
                if vb.get("birra"):
                    nome_b = _estrai_nome_bevanda(vb["birra"])
                    if nome_b:
                        vb_arricchito["birra_links"] = _link_vino_birra(nome_b, "birra")
                        vb_arricchito["birra_query"] = nome_b
                vb = vb_arricchito
            nome_out = r.get("nome","")
            proc_out = _parse(r.get("procedimento")) or []
            appl_out = _parse(r.get("applicazioni")) or []
            pc_out = r.get("punto_critico") or ""
            esp_out = r.get("esperimento") or ""
            lim_out = r.get("limite") or ""
            tw_out = r.get("twist") or ""
            if lang=="en":
                if r.get("nome_en"): nome_out=r["nome_en"]
                if r.get("procedimento_en"): proc_out=_parse(r.get("procedimento_en")) or proc_out
                if r.get("applicazioni_en"): appl_out=_parse(r.get("applicazioni_en")) or appl_out
                if r.get("punto_critico_en"): pc_out=r["punto_critico_en"]
                if r.get("esperimento_en"): esp_out=r["esperimento_en"]
                if r.get("limite_en"): lim_out=r["limite_en"]
                if r.get("twist_en"): tw_out=r["twist_en"]
            elif lang=="es":
                if r.get("nome_es"): nome_out=r["nome_es"]
                if r.get("procedimento_es"): proc_out=_parse(r.get("procedimento_es")) or proc_out
                if r.get("applicazioni_es"): appl_out=_parse(r.get("applicazioni_es")) or appl_out
                if r.get("punto_critico_es"): pc_out=r["punto_critico_es"]
                if r.get("esperimento_es"): esp_out=r["esperimento_es"]
                if r.get("limite_es"): lim_out=r["limite_es"]
                if r.get("twist_es"): tw_out=r["twist_es"]
            fen_list = _parse(r.get("fenomeni")) or []
            if fenomeno:
                ids_norm = [str(f).strip() for f in fen_list] if isinstance(fen_list,list) else []
                if fenomeno not in ids_norm and not any(fenomeno in str(f) for f in ids_norm):
                    continue
            result.append({
                "id":r.get("id",""),"nome":nome_out,"disciplina":r.get("disciplina",""),
                "descrizione":desc,
                "ingredienti":_parse(r.get("ingredienti")) or [],
                "fenomeni":fen_list,
                "tecniche":_parse(r.get("tecniche")) or [],
                "numeri":_parse(r.get("numeri")) or {},
                "punto_critico":pc_out,
                "abbinamenti":_parse(r.get("abbinamenti")) or {},
                "vino_birra":vb,
                "procedimento":proc_out,
                "immagine":r.get("immagine") or "",
                "immagine_autore":r.get("immagine_autore") or "",
                "immagine_url_fonte":r.get("immagine_url_fonte") or "",
                "tempo_prep":r.get("tempo_prep"),
                "tempo_cottura":r.get("tempo_cottura"),
                "difficolta":r.get("difficolta") or "",
                "porzioni":r.get("porzioni") or "",
                "applicazioni":appl_out,
                "twist_di":r.get("twist_di") or None,
                "origine": ("canonica" if any(str(r.get("id","")).startswith(px) for px in ("ric-cls","ric-base","ric-iba"))
                            else "variante"),  # cls/base/iba = canoniche verificate; fig/gen = variante generata
                "esperimento":esp_out,
                "limite":lim_out,
                "twist":tw_out
            })
        return jsonify(result)
    except Exception as e:
        import traceback
        return jsonify({"errore":_testo_errore(e)}), 500

@bp.route("/v1/ricetta/<rid>/twist", methods=["POST"])
def ricetta_twist(rid):
    """Twist: genera una variante di una ricetta esistente per creare voci-menu al volo.
    Body JSON: {modifica: 'rendi vegano' | 'versione bar' | 'sostituisci X con Y', salva: false, lang: 'it'}
    """
    import json as _j, re as _re, unicodedata
    from db import carica_grafo, _get_conn, _release_conn
    from builder import genera_twist
    body = request.json or {}
    modifica = body.get("modifica","").strip()
    lang = body.get("lang","it")
    salva = bool(body.get("salva", False))
    if not modifica:
        return jsonify({"errore":"modifica mancante (es. 'rendi vegano', 'versione bar')"}), 400
    if salva and not _utente_per_salvare(body):
        return jsonify(_SALVA_SERVE_ACCESSO), 401
    # Limitatore AI delle pagine pubbliche (come abbina/quiz/supporto), budget "twist:"
    from utils import limite_ai_rotta
    _bloccata = limite_ai_rotta("twist")
    if _bloccata is not None:
        return _bloccata
    db = carica_grafo()
    # carico la ricetta madre
    try:
        rows = db.execute("SELECT id,nome,disciplina,descrizione,ingredienti,fenomeni,tecniche,numeri,punto_critico FROM ricette WHERE id=%s", (rid,)).fetchall()
        row = rows[0] if rows else None
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)}), 500
    if not row:
        return jsonify({"errore":"ricetta madre non trovata"}), 404
    def _p(v):
        if v is None: return None
        if isinstance(v,(list,dict)): return v
        try: return _j.loads(v)
        except: return v
    madre = {"id":row["id"] if hasattr(row,"keys") else row[0],
             "nome":row["nome"] if hasattr(row,"keys") else row[1],
             "disciplina":row["disciplina"] if hasattr(row,"keys") else row[2],
             "ingredienti":_p(row["ingredienti"] if hasattr(row,"keys") else row[4]) or [],
             "fenomeni":_p(row["fenomeni"] if hasattr(row,"keys") else row[5]) or [],
             "numeri":_p(row["numeri"] if hasattr(row,"keys") else row[7]) or {},
             "punto_critico":(row["punto_critico"] if hasattr(row,"keys") else row[8]) or ""}
    variante = genera_twist(madre, modifica, lang=lang)
    if variante.get("errore"):
        return jsonify(variante), 422
    variante["twist_di"] = rid
    # salvataggio opzionale
    if salva and variante.get("nome"):
        try:
            slug = unicodedata.normalize("NFKD", variante["nome"].lower()).encode("ascii","ignore").decode()
            slug = _re.sub(r"[^a-z0-9]+","-",slug).strip("-")[:40]
            nid = f"ric-twist-{slug}"
            conn = _get_conn(); cur = conn.cursor()
            cur.execute("""INSERT INTO ricette (id,nome,disciplina,descrizione,ingredienti,fenomeni,numeri,punto_critico,procedimento,applicazioni,tempo_prep,tempo_cottura,difficolta,porzioni,twist_di)
                VALUES (%s,%s,%s,%s,%s::jsonb,%s::jsonb,%s::jsonb,%s,%s::jsonb,%s::jsonb,%s,%s,%s,%s,%s)
                ON CONFLICT (id) DO NOTHING""",
                (nid, variante["nome"], madre["disciplina"], variante.get("descrizione",""),
                 _j.dumps(variante.get("ingredienti",[]),ensure_ascii=False),
                 _j.dumps(variante.get("fenomeni",[]),ensure_ascii=False),
                 _j.dumps(variante.get("numeri",{}),ensure_ascii=False),
                 variante.get("punto_critico",""),
                 _j.dumps(variante.get("procedimento",[]),ensure_ascii=False),
                 _j.dumps(variante.get("applicazioni",[]),ensure_ascii=False),
                 variante.get("tempo_prep"), variante.get("tempo_cottura"),
                 variante.get("difficolta",""), variante.get("porzioni",""), rid))
            conn.commit(); cur.close(); _release_conn(conn)
            variante["_salvata"] = True; variante["id"] = nid
        except Exception as se:
            variante["_salvata"] = False; variante["_errore_salvataggio"] = _testo_errore(se)
    return jsonify(variante)

@bp.route("/v1/tecniche")
def api_tecniche_list():
    """Lista tecniche (nodi type='Tecnica'). ?disc=cucina&lang=it&famiglia=calore_secco"""
    import json as _j
    from db import carica_grafo
    disc = request.args.get("disc","")
    lang = request.args.get("lang","it")
    famiglia = request.args.get("famiglia","")
    db = carica_grafo()
    try:
        rows = db.execute(
            "SELECT id, name, data FROM nodes WHERE type='Tecnica' ORDER BY name"
        ).fetchall()
        result = []
        for row in rows:
            r = dict(row) if hasattr(row,"keys") else {"id":row[0],"name":row[1],"data":row[2]}
            data = r.get("data") or {}
            if isinstance(data, str):
                try: data = _j.loads(data)
                except: data = {}
            # filtro per disciplina
            if disc and data.get("disciplina") not in (disc, "trasversale"):
                continue
            if famiglia and data.get("famiglia") != famiglia:
                continue
            scheda = data.get("scheda","")
            if lang=="en" and data.get("scheda_en"): scheda = data["scheda_en"]
            elif lang=="es" and data.get("scheda_es"): scheda = data["scheda_es"]
            result.append({
                "id": r.get("id",""),
                "nome": r.get("name",""),
                "famiglia": data.get("famiglia",""),
                "disciplina": data.get("disciplina",""),
                "scheda": scheda,
                "numeri": data.get("numeri",""),
                "esecuzione": data.get("esecuzione",""),
                "errori_comuni": data.get("errori_comuni",""),
                "fenomeni_sfruttati": data.get("fenomeni_sfruttati",[]),
            })
        return jsonify(result)
    except Exception as e:
        import traceback
        return jsonify({"errore":_testo_errore(e)}), 500

@bp.route("/v1/tecnica/<tec_id>")
def api_tecnica_dettaglio(tec_id):
    """Dettaglio di una tecnica: scheda completa + ricette che la usano + fenomeni sfruttati."""
    import json as _j
    from db import carica_grafo
    lang = request.args.get("lang","it")
    db = carica_grafo()
    try:
        # la tecnica
        row = db.execute("SELECT id, name, data FROM nodes WHERE id=%s AND type='Tecnica'", (tec_id,)).fetchone()
        if not row:
            return jsonify({"errore":"tecnica non trovata"}), 404
        r = dict(row) if hasattr(row,"keys") else {"id":row[0],"name":row[1],"data":row[2]}
        data = r.get("data") or {}
        if isinstance(data,str):
            try: data=_j.loads(data)
            except: data={}
        scheda = data.get("scheda","")
        if lang=="en" and data.get("scheda_en"): scheda=data["scheda_en"]
        elif lang=="es" and data.get("scheda_es"): scheda=data["scheda_es"]

        # ricette che usano questa tecnica (JSONB contains)
        ricette = []
        try:
            rows = db.execute(
                "SELECT id, nome, disciplina FROM ricette WHERE tecniche @> %s::jsonb ORDER BY nome",
                (_j.dumps([tec_id]),)
            ).fetchall()
            for rr in rows:
                rd = dict(rr) if hasattr(rr,"keys") else {"id":rr[0],"nome":rr[1],"disciplina":rr[2]}
                ricette.append(rd)
        except Exception:
            pass

        # fenomeni sfruttati (dalla data)
        fenomeni = data.get("fenomeni_sfruttati",[])

        return jsonify({
            "id": r.get("id",""),
            "nome": r.get("name",""),
            "famiglia": data.get("famiglia",""),
            "disciplina": data.get("disciplina",""),
            "scheda": scheda,
            "numeri": data.get("numeri",""),
            "esecuzione": data.get("esecuzione",""),
            "errori_comuni": data.get("errori_comuni",""),
            "fenomeni_sfruttati": fenomeni,
            "ricette_che_la_usano": ricette
        })
    except Exception as e:
        import traceback
        return jsonify({"errore":_testo_errore(e)}), 500

# ── ARRICCHIMENTO BEACHHEAD BAR: abbinamenti curati per gli spiriti chiave ──
# Il dataset Ahn è di ingredienti alimentari, non di distillati: vodka/campari/
# aperol hanno pochi o zero composti mappati. Questi abbinamenti sono da PRATICA
# BAR reale (classici verificati), non da composti aromatici. Curati a mano,
# validabili. Formato uniforme con l'output Ahn: {ingrediente, composto, overlap, perche}.
_ABBINAMENTI_BAR = {
    "vodka": ["lime", "zenzero", "mirtillo", "pepe nero", "basilico", "cetriolo", "pompelmo", "menta"],
    "campari": ["arancia", "pompelmo", "vermut rosso", "soda", "prosecco", "bergamotto"],
    "aperol": ["prosecco", "arancia", "soda", "pompelmo", "timo"],
    "gin": ["tè nero", "cannella", "noce moscata", "rosmarino", "ginepro", "cetriolo", "lime", "cardamomo"],
    "tequila": ["lime", "pompelmo", "peperoncino", "coriandolo", "agave", "arancia", "pomodoro"],
    "rum": ["lime", "menta", "zucchero di canna", "ananas", "cocco", "cannella", "vaniglia", "caffè"],
    "whisky": ["arancia", "miele", "zenzero", "cannella", "ciliegia", "cioccolato", "torba"],
    "vermut rosso": ["arancia", "gin", "campari", "chiodi di garofano", "vaniglia"],
    "vermut": ["arancia", "gin", "campari", "chiodi di garofano", "vaniglia"],
    "mezcal": ["lime", "peperoncino", "arancia", "ananas", "sale affumicato"],
    "prosecco": ["aperol", "campari", "pesca", "sambuco", "fragola"],
}
def _fascia_affinita(overlap, lang="it"):
    """Fascia di affinità qualitativa, trilingue."""
    try:
        n = float(overlap)
    except Exception:
        n = 0
    _T = {
        "molto_alta": {"it": "affinità molto alta", "en": "very high affinity", "es": "afinidad muy alta"},
        "alta": {"it": "affinità alta", "en": "high affinity", "es": "afinidad alta"},
        "media": {"it": "affinità media", "en": "medium affinity", "es": "afinidad media"},
        "presente": {"it": "affinità presente", "en": "some affinity", "es": "afinidad presente"},
        "debole": {"it": "affinità debole", "en": "weak affinity", "es": "afinidad débil"},
    }
    if lang not in ("it", "en", "es"): lang = "it"
    if n >= 100: k = "molto_alta"
    elif n >= 50: k = "alta"
    elif n >= 20: k = "media"
    elif n >= 5: k = "presente"
    else: k = "debole"
    return _T[k][lang]

def _perche_affinita(overlap, lang="it"):
    try:
        n = float(overlap)
    except Exception:
        n = 0
    import random as _rnd
    # frasi VARIE per non ripetere sempre la stessa (era "scritto coi piedi")
    _ALTA = {
        "it": ["ponte aromatico forte: molti composti in comune creano continuità di gusto",
                "affinità alta: condividono la spina dorsale aromatica, si fondono senza stridere",
                "abbinamento robusto: le molecole volatili si sovrappongono e si rinforzano",
                "legame netto: gli aromi condivisi fanno da collante tra i due ingredienti"],
        "en": ["strong aroma bridge: many shared compounds create taste continuity"],
        "es": ["puente aromático fuerte: muchos compuestos en común"],
    }
    _MEDIA = {
        "it": ["buona base: alcuni composti in comune aprono il dialogo, il resto è contrasto",
                "affinità media: si parlano su qualche nota, lasciando spazio a differenze interessanti",
                "abbinamento equilibrato: condividono abbastanza per legare, non tanto da appiattirsi"],
        "en": ["good base: some shared compounds open the dialogue"],
        "es": ["buena base: algunos compuestos en común"],
    }
    _BASSA = {
        "it": ["dialogo per contrasto: pochi composti in comune, l'interesse sta nella differenza",
                "abbinamento esplorativo: si sfiorano su poche note, da provare al banco",
                "affinità leggera: un filo aromatico li collega, il resto è avventura"],
        "en": ["contrast pairing: few shared compounds, the interest is in the difference"],
        "es": ["maridaje por contraste: pocos compuestos en común"],
    }
    if lang not in ("it", "en", "es"): lang = "it"
    if n >= 50: pool = _ALTA.get(lang, _ALTA["it"])
    elif n >= 20: pool = _MEDIA.get(lang, _MEDIA["it"])
    else: pool = _BASSA.get(lang, _BASSA["it"])
    return _rnd.choice(pool)

def _abbinamenti_bar_curati(ingrediente, max_n=8):
    key = ingrediente.strip().lower()
    lista = _ABBINAMENTI_BAR.get(key)
    if not lista:
        return None
    return [{
        "ingrediente": x,
        "composto": "abbinamento da pratica bar",
        "overlap": 90 - i * 3,
        "perche": "abbinamento classico verificato nel bartending",
    } for i, x in enumerate(lista[:max_n])]

def _segreto_di(ingrediente):
    """Trova il segreto del mestiere per un ingrediente, se presente nel suo nodo.
    Preferisce: match esatto sul nome > nodo che HA un segreto > primo parziale."""
    try:
        from db import carica_grafo, _dati
        db = carica_grafo()
        ing_it = ingrediente.lower().replace("_", " ").strip()
        # prendo TUTTI i candidati (esatti e parziali), poi scelgo il migliore
        righe = db.execute(
            "SELECT name, data FROM nodes WHERE type='Ingrediente' AND (lower(name)=? OR lower(name) LIKE ?)",
            (ing_it, f"%{ing_it}%")).fetchall()
        if not righe:
            return None
        # 1) match esatto sul nome che ha un segreto
        for r in righe:
            if (r["name"] or "").lower() == ing_it:
                seg = _dati(r["data"]).get("segreto")
                if seg:
                    return seg
        # 2) qualsiasi candidato che abbia un segreto
        for r in righe:
            seg = _dati(r["data"]).get("segreto")
            if seg:
                return seg
    except Exception:
        pass
    return None

def _display_name_locale(nome_en_raw, node_id, lang, fallback):
    """Knowledge Layer Opzione B: restituisce il nome dell'ingrediente nella lingua richiesta.
    Legge names {it,en,es} dal nodo. Carica il grafo internamente (robusto)."""
    if lang not in ("it", "en", "es"):
        lang = "it"
    try:
        if node_id:
            from db import carica_grafo as _cgl
            _dbl = _cgl()
            row = _dbl.execute("SELECT data FROM nodes WHERE id=?", (node_id,)).fetchone()
            if row:
                d = row["data"] if hasattr(row, "keys") and isinstance(row["data"], dict) else None
                if d is None:
                    import json as _j2
                    _raw = row["data"] if hasattr(row, "keys") else row[0]
                    d = _raw if isinstance(_raw, dict) else (_j2.loads(_raw) if _raw else {})
                names = d.get("names") or {}
                if names.get(lang):
                    return names[lang]
                if lang == "en" and names.get("en"):
                    return names["en"]
    except Exception:
        pass
    return fallback


@bp.route("/v1/menu/proposte", methods=["POST"])
def menu_proposte():
    """FEATURE MENÙ DA FOTO — Step 2: motore delle proposte (grafo-RAG deterministico).
    Riceve {ingredienti:[nomi], tipo:'drink_list'}. Trova le CONNESSIONI REALI nel Flavor
    Network tra gli ingredienti forniti (composti aromatici condivisi), le raggruppa in
    proposte (coppie forti + triangoli), ognuna con un 'proof' verificabile.
    Nessuna allucinazione: le connessioni vengono SOLO dal grafo, non inventate dall'AI.
    Freemium: gratis vede il riconoscimento + le prime 2 proposte; il resto è Pro."""
    body = request.json or {}
    ingredienti = [x.strip() for x in (body.get("ingredienti") or []) if x and x.strip()]
    if len(ingredienti) < 2:
        return jsonify({"errore": "servono almeno 2 ingredienti", "proposte": []}), 400

    # mappo ogni ingrediente: uso l'alias se c'è, altrimenti il nome stesso.
    # (la query cerca per nome italiano su id 'ing-*', non serve l'alias inglese)
    ahn_map = {}  # nome_utente -> alias (o nome stesso)
    for ing in ingredienti:
        a = _alias_ahn(ing)
        ahn_map[ing] = a or ing

    if not DATABASE_URL or len(ahn_map) < 2:
        return jsonify({"ingredienti": ingredienti, "proposte": [],
                        "nota": "Connessioni non disponibili per questi ingredienti."})

    try:
        conn = _get_conn(); cur = conn.cursor()
        # per ogni COPPIA di ingredienti mappati, conto i composti condivisi (forza del legame)
        coppie = []
        items = list(ahn_map.items())
        for i in range(len(items)):
            for j in range(i+1, len(items)):
                n1, a1 = items[i]; n2, a2 = items[j]
                # Come /v1/abbina: parto da n1, prendo TUTTI i suoi archi di abbinamento,
                # e cerco n2 tra i partner. Il grafo ha DUE sistemi di id: 'ahn_*' (inglese,
                # ahn_strawberry) e 'ing-*' (italiano). Cerco n1 in entrambi, e riconosco n2
                # sia col nome italiano che con l'alias inglese (a2, es. tomato). Niente LIMIT.
                def _norm_acc(s):
                    return (s.lower().replace("à","a").replace("è","e").replace("é","e")
                            .replace("ì","i").replace("ò","o").replace("ù","u").strip())
                s1 = _norm_acc(n1); s2 = _norm_acc(n2)
                # alias inglese di n1 e n2 (per il sistema ahn_*)
                a1_en = _norm_acc(a1) if a1 and a1 != n1 else ""
                a2_en = _norm_acc(a2) if a2 and a2 != n2 else ""
                cur.execute("""
                    SELECT nt.name, translate(lower(e.to_id),'àèéìòù','aeeiou') AS toid,
                           (e.data->>'overlap')::numeric AS ov
                    FROM edges e
                    JOIN nodes nf ON nf.id = e.from_id
                    JOIN nodes nt ON nt.id = e.to_id
                    WHERE e.relation='abbinamento_aromatico'
                      AND (translate(lower(e.from_id),'àèéìòù','aeeiou') LIKE %s
                        OR translate(lower(e.from_id),'àèéìòù','aeeiou') LIKE %s
                        OR translate(lower(nf.name),'àèéìòù','aeeiou') LIKE %s)
                """, (f"%{s1.replace(' ','-')}%", f"%{a1_en}%" if a1_en else "%__nomatch__%", f"%{s1}%"))
                forza = 0
                for rname, rtoid, rov in cur.fetchall():
                    partner = _norm_acc(rname or "")
                    toid = rtoid or ""
                    ok = (s2 in partner or s2.replace(" ", "-") in toid
                          or (a2_en and (a2_en in partner or a2_en in toid)))
                    if ok and rov and int(float(rov)) > forza:
                        forza = int(float(rov))
                if forza > 0:
                    coppie.append({"a": n1, "b": n2, "forza": forza})
        cur.close(); _release_conn(conn)

        # ordino le coppie per forza del legame
        coppie.sort(key=lambda x: -x["forza"])

        # FALLBACK: se ci sono poche connessioni forti, aggiungo proposte esplorative
        # (combinazioni degli ingredienti disponibili, con forza dichiarata onestamente)
        nomi = list(ahn_map.keys())
        if len(coppie) < 2 and len(nomi) >= 2:
            esistenti = {frozenset([c["a"],c["b"]]) for c in coppie}
            for i in range(len(nomi)):
                for j in range(i+1, len(nomi)):
                    fs = frozenset([nomi[i], nomi[j]])
                    if fs not in esistenti:
                        coppie.append({"a": nomi[i], "b": nomi[j], "forza": 0, "esplorativa": True})
                        esistenti.add(fs)

        # costruisco le proposte: coppie forti + triangoli (A-B-C tutti connessi)
        proposte = []
        # 1) triangoli: tre ingredienti tutti connessi tra loro
        conn_set = {(c["a"], c["b"]) for c in coppie} | {(c["b"], c["a"]) for c in coppie}
        usati_tri = set()
        nomi = list(ahn_map.keys())
        for i in range(len(nomi)):
            for j in range(i+1, len(nomi)):
                for k in range(j+1, len(nomi)):
                    a, b, c = nomi[i], nomi[j], nomi[k]
                    if (a,b) in conn_set and (b,c) in conn_set and (a,c) in conn_set:
                        conns = sum(1 for c2 in coppie if set([c2["a"],c2["b"]]) <= set([a,b,c]))
                        proposte.append({
                            "tipo": "triangolo", "ingredienti": [a,b,c],
                            "nome": f"{a.capitalize()}, {b} e {c}",
                            "connessioni": conns,
                            "proof": {"ingredienti_disponibili": 3, "connessioni_aromatiche": conns}
                        })
                        usati_tri |= {a,b,c}
        # 2) coppie non già coperte da un triangolo
        for c in coppie[:6]:
            if not ({c["a"],c["b"]} <= usati_tri):
                esplorativa = c.get("esplorativa") or c["forza"]==0
                proposte.append({
                    "tipo": "coppia", "ingredienti": [c["a"], c["b"]],
                    "nome": f'{c["a"].capitalize()} e {c["b"]}',
                    "connessioni": c["forza"],
                    "esplorativa": esplorativa,
                    "proof": {"ingredienti_disponibili": 2,
                              "connessioni_aromatiche": c["forza"],
                              "nota": "da esplorare al banco" if esplorativa else "legame verificato"}
                })
        # ordino: triangoli prima, poi legami forti, poi esplorative
        proposte.sort(key=lambda p: (0 if p["tipo"]=="triangolo" else 1, 1 if p.get("esplorativa") else 0, -p["connessioni"]))

        # SPRINT 2 — etichetta di robustezza leggibile per ogni proposta (punto revisori)
        for pr in proposte:
            c = pr.get("connessioni", 0)
            if pr.get("esplorativa") or c == 0:
                pr["robustezza"] = "da esplorare"
            elif c >= 3:
                pr["robustezza"] = "forte"
            else:
                pr["robustezza"] = "media"

        return jsonify({
            "ingredienti": ingredienti,
            "ingredienti_mappati": list(ahn_map.keys()),
            "proposte": proposte[:8],
            "totale": len(proposte),
            "fonte": "Dataset Ahn 2011 (CC BY) — connessioni per composti aromatici condivisi"
        })
    except Exception as e:
        import traceback
        print(f"[PROPOSTE ERRORE] {e}\n{traceback.format_exc()[-500:]}", flush=True)
        # SPRINT 2 — mai 500 all'utente: fallback che permette di continuare a costruire il menu a mano
        return jsonify({
            "ingredienti": ingredienti,
            "proposte": [],
            "stato": "errore_recuperabile",
            "messaggio": "Non sono riuscito a calcolare gli abbinamenti in questo momento. "
                         "Puoi comporre le voci del menu a mano e continuare.",
            "puoi_inserire_a_mano": True}), 200


@bp.route("/v1/menu/naming", methods=["POST"])
def menu_naming():
    """FEATURE MENÙ — nome suggerito per una voce (l'AI nomina, non inventa la scienza).
    Riceve {ingredienti:[...], disciplina, tecnica?}. Restituisce un nome breve e
    suggestivo. L'utente resta padrone: è solo una proposta pre-compilata."""
    from flask import request as _rq, jsonify as _js
    from utils import ip_client
    _ip = ip_client()   # IP messo dall'edge, mai X-Forwarded-For a sinistra (revisore 19/12 notte)
    if not _check_rate_limit(_ip):
        return _js({"errore": "Troppe richieste. Attendi un momento."}), 429
    body = request.json or {}
    ingredienti = body.get("ingredienti", [])
    disciplina = (body.get("disciplina") or "").strip()
    tecnica = (body.get("tecnica") or "").strip()
    if not ingredienti:
        return jsonify({"nome": ""})
    # Limitatore AI delle pagine pubbliche (come abbina/quiz/supporto), budget "naming:"
    from utils import limite_ai_rotta
    _bloccata = limite_ai_rotta("naming")
    if _bloccata is not None:
        return _bloccata
    ing_str = ", ".join(str(i) for i in ingredienti[:6])
    tipo = {"bar":"cocktail/drink", "bakery":"lievitato/pizza", "cucina":"piatto"}.get(disciplina, "piatto o drink")
    tec_str = f" La tecnica usata è: {tecnica}." if tecnica else ""
    prompt = (
        f"Sei un menu writer di alto livello per locali F&B. "
        f"Inventa UN nome breve, evocativo e originale (2-4 parole) per una voce di menù ({tipo}) "
        f"a base di: {ing_str}.{tec_str} "
        f"REGOLA FONDAMENTALE: NON elencare gli ingredienti. Crea un nome vero, come su una carta reale. "
        f"Esempi dello stile giusto: ingredienti fragola/basilico/limone → 'Rosso Giardino' o 'Basil Smash'; "
        f"polpo/limone/prezzemolo → 'Mediterraneo' o 'Scoglio'; gin/pompelmo → 'Pompelmo Bruciato'. "
        f"Esempi SBAGLIATI (mai così): 'Fragola, Basilico e Limone', 'Polpo con Limone'. "
        f"Rispondi SOLO col nome inventato, senza virgolette né punteggiatura finale."
    )
    def _pulisci(n):
        return (n or "").strip().split("\n")[0].strip().strip('"').strip("'").rstrip(".").strip()[:50]

    def _elenca_ingredienti(nome):
        # il nome "sta elencando" se contiene 2+ degli ingredienti dati: e' il
        # difetto da bloccare ("Fragola e Basilico"). Guardia deterministica.
        import re as _re
        nl = " " + _re.sub(r"[^a-zàèéìòùA-Z ]", " ", (nome or "").lower()) + " "
        toks = []
        for i in ingredienti[:6]:
            t = _re.sub(r"[^a-zàèéìòù ]", "", str(i).lower()).strip()
            for w in t.split():
                if len(w) >= 4:
                    toks.append(w)
        hits = sum(1 for w in set(toks) if (" " + w) in nl or (w + " ") in nl)
        return hits >= 2

    try:
        import ai_gateway as GW
        nome = _pulisci(GW.route_fast(prompt, max_tokens=24, temperature=0.9))
        # se elenca gli ingredienti, un secondo tentativo piu' severo, poi si molla
        if nome and _elenca_ingredienti(nome):
            prompt2 = (
                prompt + " ATTENZIONE: il tentativo precedente elencava gli ingredienti ed e' "
                "SBAGLIATO. NON scrivere nessuno di questi ingredienti nel nome: " + ing_str + ". "
                "Dai un nome di fantasia, un'immagine o un luogo, non la lista."
            )
            nome2 = _pulisci(GW.route_fast(prompt2, max_tokens=24, temperature=1.0))
            nome = nome2 if (nome2 and not _elenca_ingredienti(nome2)) else ""
        return jsonify({"nome": nome, "ingredienti": ingredienti})
    except Exception as e:
        print(f"[NAMING ERRORE] {e}", flush=True)
        return jsonify({"nome": "", "errore": _testo_errore(e)})


@bp.route("/v1/menu/tecniche", methods=["POST"])
def menu_tecniche():
    """FEATURE MENÙ — tecniche pertinenti per una voce di menù.
    Riceve {disciplina:'cucina'|'bar'|..., ingredienti:[...]}. Restituisce le tecniche
    del database (nodi Tecnica) pertinenti alla disciplina, coi loro numeri-bersaglio.
    Serve nel laboratorio: 'cosa posso farci' con i target verificabili col Mirino."""
    import json as _j
    from db import carica_grafo
    body = request.json or {}
    disc = (body.get("disciplina") or "").strip()
    lang = body.get("lang","it")
    db = carica_grafo()
    try:
        rows = db.execute("SELECT id, name, data FROM nodes WHERE type='Tecnica' ORDER BY name").fetchall()
        tecniche = []
        for row in rows:
            r = dict(row) if hasattr(row,"keys") else {"id":row[0],"name":row[1],"data":row[2]}
            data = r.get("data") or {}
            if isinstance(data,str):
                try: data = _j.loads(data)
                except: data = {}
            # filtro per disciplina (trasversale sempre incluso)
            if disc and data.get("disciplina") not in (disc, "trasversale"):
                continue
            numeri = data.get("numeri","")
            if not numeri: continue  # solo tecniche con numeri-bersaglio
            tecniche.append({
                "id": r.get("id",""),
                "nome": r.get("name",""),
                "famiglia": data.get("famiglia",""),
                "numeri": numeri,
                "esecuzione": (data.get("esecuzione","") or "")[:200],
            })
        return jsonify({"disciplina": disc, "tecniche": tecniche, "totale": len(tecniche)})
    except Exception as e:
        import traceback
        print(f"[TECNICHE ERRORE] {e}\n{traceback.format_exc()[-400:]}", flush=True)
        return jsonify({"errore": _testo_errore(e), "tecniche": []}), 500


@bp.route("/prezzi_mercato/<ingrediente>")
@bp.route("/prezzi_mercato/<ingrediente>/<area>")
def prezzi_mercato(ingrediente, area="it"):
    """PR1 — Prezzi di mercato orientativi per area geografica.
    Fonte attuale: dati medi ISMEA incorporati nel grafo (campo prezzo_mercato).
    Futuro: aggiornamento automatico via API ISMEA/Eurostat/USDA."""
    db = carica_grafo()
    # cerca il nodo prodotto per nome
    nodi = db.execute(
        "SELECT id, name, data FROM nodes WHERE lower(name) LIKE lower(?) AND type='Prodotto' LIMIT 5",
        (f"%{ingrediente}%",)
    ).fetchall()
    risultati = []
    for n in nodi:
        d = _dati(n["data"])
        prezzo = d.get(f"prezzo_mercato_{area}") or d.get("prezzo_mercato_it")
        if prezzo:
            risultati.append({
                "ingrediente": n["name"],
                "id": n["id"],
                "prezzo": prezzo,
                "area": area,
                "fonte": "ISMEA/orientativo",
                "nota": "Prezzo medio di mercato orientativo — non vincolante"
            })
    if not risultati:
        return jsonify({
            "ingrediente": ingrediente,
            "area": area,
            "prezzo": None,
            "nota": "Prezzo non disponibile — usa i prezzi del tuo fornitore in Cifra"
        })
    return jsonify({"risultati": risultati, "totale": len(risultati)})


@bp.route("/v1/foto-analisi", methods=["POST"])
def foto_analisi():
    """Pipeline foto → analisi scientifica.
    Riceve immagine multipart (campo 'immagine') o JSON con base64 (campo 'immagine_b64').
    Restituisce ingredienti riconosciuti, abbinamenti aromatici, fenomeni fisici, output AI.
    Gate: FOTO SOLO PRO (feature riservata agli abbonati, costa OpenAI Vision).
    Revisione interna #879, secondo giro (P1): corpo controllato dall'intestazione PRIMA di leggerlo, file letto al
    massimo fino a MAX_BYTE_CARICATI (anche in base64); foto non valida = 400 onesto (P2: prima rispondeva 200)."""
    from flask import request as _rq, jsonify as _js
    from preparazione_foto import FotoNonValida, MAX_BYTE_CARICATI, MAX_CORPO_UNA_FOTO, corpo_troppo_grande, \
        leggi_file_limitato
    _lang_q = request.args.get("lang", "it")
    _lang_q = _lang_q if _lang_q in ("it", "en", "es") else "it"
    if corpo_troppo_grande(MAX_CORPO_UNA_FOTO):
        return _risposta_foto_non_valida(FotoNonValida("troppo_grande", peso=True), _lang_q)
    _ip = _rq.headers.get("X-Forwarded-For", _rq.remote_addr or "?").split(",")[0].strip()
    if not _check_rate_limit(_ip):
        return _js({"errore": "Troppe richieste. Attendi un momento."}), 429
    if not _check_rate_limit_ai(_chiave_rate()):
        return _js({"errore":"rate_limit","messaggio":"Troppe analisi foto. Attendi un minuto."}), 429
    from utils import _e_pro
    # token dal corpo del modulo o dall'header, mai dall'indirizzo (audit R14)
    _tok = (request.form.get("token") or request.headers.get("X-Token","") or "")
    _uid = _utente_da_token(_tok) if _tok else None
    if not _e_pro(_uid):
        return jsonify({"errore": "solo_pro", "solo_pro": True,
            "messaggio": "L'analisi foto è una funzione Pro. Abbonati per usarla."}), 402
    lang = request.args.get("lang", request.json.get("lang", "it") if request.is_json else "it")

    # lettura immagine — multipart o base64
    img_bytes = None
    media_type = "image/jpeg"
    if "immagine" in request.files:
        f = request.files["immagine"]
        try:
            img_bytes = leggi_file_limitato(f)
        except FotoNonValida as fe:
            return _risposta_foto_non_valida(fe, _lang_q)
        media_type = f.content_type or "image/jpeg"
    elif request.is_json and request.json.get("immagine_b64"):
        import base64, binascii
        raw_b64 = request.json["immagine_b64"]
        # input malformato → 400, non 500: il campo deve essere una stringa base64
        if not isinstance(raw_b64, str):
            return jsonify({"errore": "'immagine_b64' deve essere una stringa base64"}), 400
        # gestisce sia il raw base64 sia il data-url
        if "," in raw_b64:
            header, raw_b64 = raw_b64.split(",", 1)
            media_type = header.split(":")[1].split(";")[0] if ":" in header else "image/jpeg"
        try:
            img_bytes = base64.b64decode(raw_b64)
        except (binascii.Error, ValueError):
            return jsonify({"errore": "'immagine_b64' non è base64 valido"}), 400
        if len(img_bytes) > MAX_BYTE_CARICATI:
            return _risposta_foto_non_valida(FotoNonValida("troppo_grande", peso=True), _lang_q)
    if not img_bytes:
        return jsonify({"errore": "immagine mancante — invia 'immagine' (multipart) o 'immagine_b64' (base64)"}), 400

    try:
        from foto import analizza_foto
        risultato = analizza_foto(img_bytes, media_type=media_type, lang=lang)
        # foto non valida (preparazione_foto, con LETTURA_FOTO_SCHEDE=claude): errore dell'UTENTE = 400 onesto,
        # come dichiarato nella PR (prima usciva con 200)
        if isinstance(risultato, dict) and str(risultato.get("codice") or "").startswith("foto_"):
            # terzo giro: decodifiche occupate oltre l'attesa massima = 503 «riprova tra poco», non 400
            from preparazione_foto import CODICE_OCCUPATO
            return jsonify(risultato), (503 if risultato["codice"] == "foto_" + CODICE_OCCUPATO else 400)
        return jsonify(risultato)
    except Exception as e:
        import traceback
        tb = traceback.format_exc()
        print(f"[FOTO ERRORE] {e}\n{tb}", flush=True)
        return jsonify({"errore": _testo_errore(e)}), 500


# ── 14 allergeni obbligatori UE (Reg. 1169/2011) — mappa tag OFF → nome IT ──
_ALLERGENI_UE = {
    "gluten":"Glutine", "crustaceans":"Crostacei", "eggs":"Uova", "fish":"Pesce",
    "peanuts":"Arachidi", "soybeans":"Soia", "milk":"Latte", "nuts":"Frutta a guscio",
    "celery":"Sedano", "mustard":"Senape", "sesame-seeds":"Sesamo", "sulphur-dioxide-and-sulphites":"Solfiti",
    "lupin":"Lupini", "molluscs":"Molluschi",
}

def _mappa_allergeni_off(tags):
    """Converte i tag allergeni di Open Food Facts (es. 'en:milk') nei 14 nomi UE in italiano.
    Deterministico: nessuna AI. Ritorna lista ordinata di nomi IT riconosciuti."""
    out = []
    for t in (tags or []):
        chiave = t.split(":")[-1].strip().lower() if ":" in t else t.strip().lower()
        nome = _ALLERGENI_UE.get(chiave)
        if nome and nome not in out:
            out.append(nome)
    return out

@bp.route("/v1/menu/barcode/<codice>", methods=["GET"])
def barcode_lookup(codice):
    """Scan codice a barre → prodotto confezionato via Open Food Facts.
    Deterministico e GRATIS (nessuna AI, nessuna chiave): riconosce prodotti di dispensa
    senza chiamata Vision. Restituisce nome, ingredienti, allergeni UE.
    Fonte: Open Food Facts (ODbL, uso commerciale consentito con attribuzione)."""
    import urllib.request, urllib.error
    codice = "".join(ch for ch in (codice or "") if ch.isdigit())
    if not (8 <= len(codice) <= 14):
        return jsonify({"errore": "codice a barre non valido"}), 400
    # solo i campi che servono (riduce il payload, come raccomanda OFF)
    campi = "product_name,product_name_it,brands,ingredients_text,ingredients_text_it,allergens_tags,image_front_small_url"
    url = f"https://world.openfoodfacts.org/api/v2/product/{codice}?fields={campi}"
    req = urllib.request.Request(url, headers={"User-Agent": "MatterLab/1.0 (matterlab.app) - contact via app"})
    try:
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", "ignore"))
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return jsonify({"trovato": False, "codice": codice,
                            "messaggio": "Prodotto non in Open Food Facts. Inseriscilo a mano."}), 200
        return jsonify({"errore": f"Open Food Facts non raggiungibile ({e.code})"}), 502
    except Exception:
        return jsonify({"errore": "Open Food Facts non raggiungibile. Riprova o inserisci a mano."}), 502

    # status 0 = codice valido ma prodotto assente (OFF risponde 200 anche in questo caso)
    if not data or data.get("status") == 0 or not data.get("product"):
        return jsonify({"trovato": False, "codice": codice,
                        "messaggio": "Prodotto non trovato. Inseriscilo a mano."}), 200

    p = data["product"]
    nome = (p.get("product_name_it") or p.get("product_name") or "").strip()
    marca = (p.get("brands") or "").split(",")[0].strip()
    ingredienti_txt = (p.get("ingredients_text_it") or p.get("ingredients_text") or "").strip()
    allergeni = _mappa_allergeni_off(p.get("allergens_tags"))
    return jsonify({
        "trovato": True,
        "codice": codice,
        "nome": nome or (marca or "Prodotto senza nome"),
        "marca": marca,
        "ingredienti_testo": ingredienti_txt,
        "allergeni": allergeni,
        "immagine": p.get("image_front_small_url", ""),
        "fonte": "Open Food Facts",
        # onestà: il dato è crowdsourced, non una fonte normativa
        "avviso": "Dati da Open Food Facts. Verifica sempre la composizione effettiva.",
    })


@bp.route("/v1/menu/riconosci-ingredienti", methods=["POST"])
def riconosci_ingredienti():
    """FEATURE MENÙ DA FOTO — Step 1: riconoscimento ingredienti.
    Riceve una o più immagini (multipart 'immagini' multiple, o JSON con 'immagini_b64' lista).
    Usa Vision in JSON Mode con schema rigido. Restituisce lista ingredienti da validare.
    Freemium: il RICONOSCIMENTO è gratis (effetto WOW). La generazione del menù sarà Pro.
    Costo contenuto: 1 chiamata Vision per foto (max 6)."""
    from flask import request as _rq, jsonify as _js
    from utils import ip_client
    # Revisione interna #879, secondo giro: lingua della richiesta (prima i messaggi della foto erano sempre in
    # italiano) e P1: corpo controllato dall'intestazione PRIMA di leggerlo (rotta pubblica), ogni file letto al
    # massimo fino a MAX_BYTE_CARICATI, al massimo 6 file letti.
    from preparazione_foto import FotoNonValida, MAX_BYTE_CARICATI, MAX_CORPO_PIU_FILE, corpo_troppo_grande, \
        leggi_file_limitato
    lang = request.args.get("lang", "it")
    lang = lang if lang in ("it", "en", "es") else "it"
    if corpo_troppo_grande(MAX_CORPO_PIU_FILE):
        return _risposta_foto_non_valida(FotoNonValida("troppo_grande", peso=True), lang)
    _ip = ip_client()   # IP messo dall'edge, mai X-Forwarded-For a sinistra (revisore 19/12 notte)
    if not _check_rate_limit(_ip):
        return _js({"errore": "Troppe richieste. Attendi un momento."}), 429
    import base64, json as _json
    # raccolgo le immagini (max 6)
    imgs = []  # lista di (bytes, media_type)
    if request.files:
        for key in request.files:
            for f in request.files.getlist(key):
                if len(imgs) >= 6:
                    break
                try:
                    imgs.append((leggi_file_limitato(f), f.content_type or "image/jpeg"))
                except FotoNonValida as fe:
                    return _risposta_foto_non_valida(fe, lang)
    elif request.is_json and request.json.get("immagini_b64"):
        import binascii
        lista_b64 = request.json["immagini_b64"]
        # input malformato → 400, non 500: deve essere una lista di stringhe base64
        if not isinstance(lista_b64, list):
            return jsonify({"errore": "'immagini_b64' deve essere una lista di stringhe base64"}), 400
        for raw in lista_b64[:6]:
            if not isinstance(raw, str):
                return jsonify({"errore": "ogni elemento di 'immagini_b64' deve essere una stringa base64"}), 400
            mt = "image/jpeg"
            if "," in raw:
                header, raw = raw.split(",", 1)
                mt = header.split(":")[1].split(";")[0] if ":" in header else "image/jpeg"
            try:
                imgs.append((base64.b64decode(raw), mt))
            except (binascii.Error, ValueError):
                return jsonify({"errore": "'immagini_b64' contiene base64 non valido"}), 400
            if len(imgs[-1][0]) > MAX_BYTE_CARICATI:
                return _risposta_foto_non_valida(FotoNonValida("troppo_grande", peso=True), lang)
        if request.json.get("lang") in ("it", "en", "es"):
            lang = request.json["lang"]
    imgs = imgs[:6]
    if not imgs:
        return jsonify({"errore": "nessuna immagine — invia 'immagini' (multipart) o 'immagini_b64' (lista base64)"}), 400
    # Limitatore AI delle pagine pubbliche (come abbina/quiz/supporto), budget "riconosci:".
    # Revisione 22/12 (stesso schema di B2 equilibrio, PR #816): il limitatore conta OGNI singola
    # chiamata di riconoscimento, non la richiesta. Si consulta subito prima di ogni foto (fino a 6)
    # e subito prima dell'eventuale ripiego su Claude vision (una seconda chiamata). Se dice no
    # alla prima foto: 429 come prima, zero chiamate. Se dice no più avanti: niente altre chiamate,
    # si risponde con le foto già lette e l'analisi è dichiarata parziale.
    from utils import entro_limite_ai_pubblico, MSG_TROPPE_RICHIESTE_AI
    _lim = {"bloccato": False}

    def _consenti():
        if _lim["bloccato"]:
            return False
        if entro_limite_ai_pubblico("riconosci:"):
            return True
        _lim["bloccato"] = True
        return False

    # prompt JSON Mode rigido: solo materie prime alimentari, no stoviglie/sfondo
    prompt = (
        "Sei un assistente per chef e bartender. Analizza l'immagine e identifica SOLO gli "
        "ingredienti alimentari e le materie prime commestibili (frutta, verdura, carne, pesce, "
        "erbe, spezie, distillati, vini, latticini, farine). IGNORA stoviglie, contenitori, "
        "cassette, sfondi, mani, utensili. Rispondi ESCLUSIVAMENTE con un oggetto JSON valido, "
        "senza testo prima o dopo, in questo schema:\n"
        '{"ingredienti":[{"nome":"<nome italiano>","categoria":"<proteine|vegetali|frutta|erbe|spezie|distillati|vini|latticini|farine|altro>","confidenza":<0-1>}]}'
        "\nSe non riconosci nulla di commestibile, restituisci {\"ingredienti\":[]}."
    )
    tutti = {}  # dedup per nome
    lette = 0   # foto per cui una chiamata di riconoscimento ha risposto
    try:
        from ai_gateway import route_vision
        for img_bytes, mt in imgs:
            if not _consenti():
                break
            try:
                out = route_vision(img_bytes, prompt, media_type=mt, prima_del_ripiego=_consenti)
            except Exception as e_rv:
                # Revisione interna #879 (P1): con LETTURA_FOTO_SCHEDE=claude una foto non valida è un errore
                # dell'UTENTE (preparazione_foto.FotoNonValida): 400 onesto, nessun registro errori né Sentry
                if isinstance(e_rv, FotoNonValida):
                    return _risposta_foto_non_valida(e_rv, lang)
                if _lim["bloccato"]:
                    break      # il limitatore ha negato il ripiego: stop, analisi parziale
                raise          # errore vero dei provider: come prima (errore_recuperabile)
            lette += 1
            # estraggo il JSON dalla risposta (robusto a eventuali backtick)
            txt = (out or "").strip()
            if txt.startswith("```"):
                txt = txt.strip("`")
                if txt.startswith("json"): txt = txt[4:]
            i0, i1 = txt.find("{"), txt.rfind("}")
            if i0 >= 0 and i1 > i0:
                try:
                    parsed = _json.loads(txt[i0:i1+1])
                    for ing in parsed.get("ingredienti", []):
                        nome = (ing.get("nome") or "").strip()
                        if not nome: continue
                        key = nome.lower()
                        if key not in tutti or (ing.get("confidenza",0) > tutti[key].get("confidenza",0)):
                            tutti[key] = {"nome": nome,
                                          "categoria": ing.get("categoria","altro"),
                                          "confidenza": round(float(ing.get("confidenza",0.8)),2)}
                except Exception:
                    pass
        if lette == 0 and _lim["bloccato"]:
            # nessuna foto letta: il limite è scattato prima della prima chiamata (o del suo ripiego)
            return jsonify({"errore": "troppe_richieste", "messaggio": MSG_TROPPE_RICHIESTE_AI}), 429
        non_lette = len(imgs) - lette
        parziale = {}
        nota_parziale = ""
        if non_lette:
            nota_parziale = (f"Analisi parziale: ho letto {lette} foto su {len(imgs)}; le altre {non_lette} "
                             f"non sono state analizzate per il limite al minuto. Riprova tra un minuto "
                             f"con quelle foto. ")
            parziale = {"parziale": True, "foto_non_analizzate": non_lette,
                        "nota_parziale": nota_parziale.strip()}
        lista = sorted(tutti.values(), key=lambda x: -x["confidenza"])
        # SPRINT 2 — robustezza: separo per confidenza e do sempre una guida, mai un vicolo cieco.
        sicuri = [x for x in lista if x["confidenza"] >= 0.6]
        da_confermare = [x for x in lista if x["confidenza"] < 0.6]
        if not lista:
            # nessun ingrediente: foto probabilmente brutta. NON è un errore: guido l'utente.
            return jsonify({
                "ingredienti": [], "totale": 0, "foto_analizzate": lette,
                "stato": "nessun_riconoscimento",
                "messaggio": nota_parziale + "Non sono riuscito a riconoscere ingredienti. La foto potrebbe essere "
                             "poco nitida o buia. Puoi riprovare con più luce, oppure aggiungere gli "
                             "ingredienti a mano qui sotto.",
                "puoi_inserire_a_mano": True, **parziale})
        return jsonify({
            "ingredienti": lista, "totale": len(lista), "foto_analizzate": lette,
            "stato": "ok",
            "sicuri": sicuri,
            "da_confermare": da_confermare,  # il frontend li mostra come chip "È corretto?"
            "messaggio": nota_parziale + (f"Ho riconosciuto {len(sicuri)} ingredienti." +
                          (f" Altri {len(da_confermare)} sono incerti: confermali o correggili."
                           if da_confermare else "")),
            "puoi_inserire_a_mano": True, **parziale})
    except Exception as e:
        import traceback
        print(f"[RICONOSCI ERRORE] {e}\n{traceback.format_exc()[-500:]}", flush=True)
        # SPRINT 2 — mai errore 500 all'utente: fallback pulito che permette di continuare a mano.
        return jsonify({
            "ingredienti": [], "totale": 0, "foto_analizzate": len(imgs),
            "stato": "errore_recuperabile",
            "messaggio": "Non sono riuscito ad analizzare la foto in questo momento. Puoi "
                         "aggiungere gli ingredienti a mano qui sotto e continuare.",
            "puoi_inserire_a_mano": True}), 200


@bp.route("/v1/tts", methods=["POST"])
def tts():
    """Text-to-speech per l'output della feature foto.
    Riceve {testo, lang?, voce?} e restituisce audio MP3.
    Solo per l'output foto (non per tutta la chat) per contenere i costi."""
    from flask import Response
    body = request.json or {}
    testo = (body.get("testo") or "").strip()
    if not testo:
        return jsonify({"errore": "testo mancante"}), 400
    # gate: VOCE SOLO PRO (output della foto, stessa feature)
    from utils import _e_pro
    _tok = (body.get("token") or request.headers.get("X-Token","") or "")
    _uid = _utente_da_token(_tok) if _tok else None
    if not _e_pro(_uid):
        return jsonify({"errore": "solo_pro", "solo_pro": True,
            "messaggio": "L'audio è una funzione Pro. Abbonati per usarlo."}), 402
    voce = body.get("voce", "onyx")  # onyx=maschile caldo, nova=femminile
    lang = body.get("lang", "it")
    try:
        import ai_gateway as GW
        audio = GW.tts_openai(testo, voce=voce, lang=lang)
        if not audio:
            return jsonify({"errore": "audio non generato"}), 500
        return Response(audio, mimetype="audio/mpeg",
                        headers={"Content-Disposition": "inline; filename=matter.mp3"})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/admin/crea-colonna-profilo", methods=["GET", "POST"])
def admin_crea_colonna_profilo():
    """Crea la colonna profilo_sensoriale UNA VOLTA (non ad ogni richiesta).
    Uso: /admin/crea-colonna-profilo"""
    import os as _os
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    if not DATABASE_URL:
        return jsonify({"ok": True, "nota": "no db"})
    try:
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute("ALTER TABLE utenti ADD COLUMN IF NOT EXISTS profilo_sensoriale JSONB DEFAULT '{}'::jsonb")
        conn.commit()
        cur.close(); _release_conn(conn)
        return jsonify({"ok": True, "messaggio": "colonna profilo_sensoriale creata/verificata"})
    except Exception as e:
        try:
            conn.rollback(); _release_conn(conn)
        except Exception:
            pass
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/admin/diag-profilo")
def admin_diag_profilo():
    """Diagnostica: cattura l'errore esatto dell'endpoint profilo. /admin/diag-profilo"""
    import os as _os, traceback as _tb
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    out = {}
    # test 1: _utente_da_token con token vuoto
    try:
        out["utente_da_token_vuoto"] = repr(_utente_da_token(""))
    except Exception as e:
        out["utente_da_token_vuoto"] = "CRASH: " + _testo_errore(e)
    # test 2: _profilo_default
    try:
        out["profilo_default"] = "ok" if _profilo_default() else "vuoto"
    except Exception as e:
        out["profilo_default"] = "CRASH: " + _testo_errore(e)
    # test 3: query sulla colonna
    try:
        conn = _get_conn(); cur = conn.cursor()
        cur.execute("SELECT profilo_sensoriale FROM utenti LIMIT 1")
        cur.fetchone(); cur.close(); _release_conn(conn)
        out["query_colonna"] = "ok"
    except Exception as e:
        try: conn.rollback(); _release_conn(conn)
        except Exception: pass
        out["query_colonna"] = "CRASH: " + _testo_errore(e)
    return jsonify(out)


# ══════════════════════════════════════════════════════════════════
# FUNNEL / KPI — tracking eventi di conversione + dashboard read-only
# Base per il pannello di controllo. Registra da subito così al lancio c'è storico.
# ══════════════════════════════════════════════════════════════════

@bp.route("/v1/funnel/track", methods=["POST"])
def funnel_track():
    """Riceve un evento del funnel dal frontend e lo registra.
    Body JSON: {evento, user_id?, email?, meta?, utm?{source,medium,campaign,content}}
    Eventi canonici: signup, activation, paywall_hit, checkout, paid, churn.
    Pubblico ma rate-limited: il frontend lo chiama nei momenti chiave del funnel."""
    from flask import request as _rq, jsonify as _js
    from ai import log_funnel
    _ip = _rq.headers.get("X-Forwarded-For", _rq.remote_addr or "?").split(",")[0].strip()
    if not _check_rate_limit(_ip):
        return _js({"ok": False, "errore": "rate_limit"}), 429
    d = request.get_json(silent=True) or {}
    evento = (d.get("evento") or "").strip()
    CANONICI = {"signup", "activation", "paywall_hit", "checkout", "paid", "churn",
                "landing_view", "trial_start", "photo_menu", "mirino_use"}
    if evento not in CANONICI:
        return jsonify({"ok": False, "errore": "evento_non_valido"}), 400
    fid = log_funnel(
        evento,
        user_id=d.get("user_id"),
        email=d.get("email"),
        meta=d.get("meta"),
        utm=d.get("utm"),
    )
    return jsonify({"ok": True, "id": fid})


@bp.route("/admin/kpi")
def admin_kpi():
    """Dashboard KPI read-only (base del pannello). /admin/kpi?giorni=30
    Restituisce conteggi per evento, conversioni tra stadi, e content→paid via UTM.
    NON scrive nulla: sola lettura. Il pannello front-end consumerà questo JSON."""
    import os as _os
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    if not DATABASE_URL:
        return jsonify({"ok": True, "nota": "no db"})
    try:
        giorni = int(request.args.get("giorni", 30))
    except Exception:
        giorni = 30
    giorni = max(1, min(giorni, 365))
    try:
        conn = _get_conn(); cur = conn.cursor()
        # la tabella potrebbe non esistere ancora (nessun evento registrato)
        cur.execute("SELECT to_regclass('funnel_eventi')")
        if not cur.fetchone()[0]:
            cur.close(); _release_conn(conn)
            return jsonify({"ok": True, "vuoto": True, "nota": "nessun evento ancora registrato"})
        # 1. conteggio per evento nel periodo
        cur.execute("""
            SELECT evento, COUNT(*) FROM funnel_eventi
            WHERE ts > NOW() - (%s || ' days')::interval
            GROUP BY evento
        """, (giorni,))
        per_evento = {r[0]: r[1] for r in cur.fetchall()}
        # 2. utenti unici per stadio (conversione del funnel)
        cur.execute("""
            SELECT evento, COUNT(DISTINCT COALESCE(user_id, email)) FROM funnel_eventi
            WHERE ts > NOW() - (%s || ' days')::interval AND (user_id IS NOT NULL OR email IS NOT NULL)
            GROUP BY evento
        """, (giorni,))
        unici = {r[0]: r[1] for r in cur.fetchall()}
        # 3. content→paid: paganti per campagna/contenuto UTM
        cur.execute("""
            SELECT COALESCE(utm_campaign,'(nessuna)'), COALESCE(utm_content,'(nessuno)'), COUNT(*)
            FROM funnel_eventi
            WHERE evento='paid' AND ts > NOW() - (%s || ' days')::interval
            GROUP BY utm_campaign, utm_content ORDER BY COUNT(*) DESC LIMIT 20
        """, (giorni,))
        content_paid = [{"campagna": r[0], "contenuto": r[1], "paganti": r[2]} for r in cur.fetchall()]
        cur.close(); _release_conn(conn)
        # conversioni chiave (guardrail: evita divisione per zero)
        def _pct(a, b): return round(100.0 * a / b, 1) if b else None
        sign = unici.get("signup", 0)
        act = unici.get("activation", 0)
        pw = unici.get("paywall_hit", 0)
        paid = unici.get("paid", 0)
        conversioni = {
            "signup_to_activation_pct": _pct(act, sign),
            "activation_to_paywall_pct": _pct(pw, act),
            "paywall_to_paid_pct": _pct(paid, pw),
            "signup_to_paid_pct": _pct(paid, sign),
        }
        return jsonify({
            "ok": True,
            "periodo_giorni": giorni,
            "eventi_totali": per_evento,
            "utenti_unici_per_stadio": unici,
            "conversioni": conversioni,
            "content_to_paid": content_paid,
        })
    except Exception as e:
        try: conn.rollback(); _release_conn(conn)
        except Exception: pass
        return jsonify({"errore": _testo_errore(e)}), 500


# ══════════════════════════════════════════════════════════════════
# GRAPH COVERAGE SCORE — diagnostica del grafo (profondità + ampiezza)
# Read-only. Misura quanto è coperta ogni disciplina: base decisionale
# per sapere DOVE il grafo è debole, sia in profondità che in ampiezza.
# ══════════════════════════════════════════════════════════════════

@bp.route("/admin/coverage")
def admin_coverage():
    """Graph Coverage Score. /admin/coverage
    Analizza il grafo reale (nodes+edges) e restituisce, per disciplina:
    fenomeni, prodotti, tecniche, errori, densità di connessioni, e i buchi
    (fenomeni senza prodotti collegati, prodotti orfani, target mancanti).
    Non scrive nulla."""
    import os as _os
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    if not DATABASE_URL:
        return jsonify({"ok": True, "nota": "no db"})
    try:
        conn = _get_conn(); cur = conn.cursor()
        cur.execute("SELECT to_regclass('nodes')")
        if not cur.fetchone()[0]:
            cur.close(); _release_conn(conn)
            return jsonify({"ok": True, "vuoto": True, "nota": "grafo non presente"})

        # 1. conteggio nodi per tipo
        cur.execute("SELECT type, COUNT(*) FROM nodes GROUP BY type")
        nodi_per_tipo = {r[0]: r[1] for r in cur.fetchall()}

        # 2. nodi per dominio × tipo (la mappa disciplina × copertura)
        cur.execute("SELECT COALESCE(domain,'(nessuno)'), type, COUNT(*) FROM nodes GROUP BY domain, type")
        per_dominio = {}
        for dom, tp, n in cur.fetchall():
            per_dominio.setdefault(dom, {})[tp] = n

        # 3. archi per relazione
        cur.execute("SELECT relation, COUNT(*) FROM edges GROUP BY relation ORDER BY COUNT(*) DESC")
        archi_per_relazione = {r[0]: r[1] for r in cur.fetchall()}
        cur.execute("SELECT COUNT(*) FROM edges")
        archi_totali = cur.fetchone()[0]

        # 4. densità: archi / nodi (quanto è connesso il grafo)
        n_nodi = sum(nodi_per_tipo.values())
        densita = round(archi_totali / n_nodi, 2) if n_nodi else 0

        # 5. BUCHI — fenomeni senza prodotti collegati (si_manifesta_in)
        cur.execute("""
            SELECT n.id, n.name FROM nodes n
            WHERE n.type='Fenomeno' AND NOT EXISTS (
                SELECT 1 FROM edges e WHERE e.from_id=n.id AND e.relation='si_manifesta_in')
            ORDER BY n.name
        """)
        fenomeni_orfani = [{"id": r[0], "nome": r[1]} for r in cur.fetchall()]

        # 6. BUCHI — fenomeni senza numero-bersaglio nel data (regola di partizione)
        # Il numero canonico è numero_bersaglio OPPURE target (fallback legacy),
        # come fa contenuto._numero_bersaglio (fonte unica di verità).
        cur.execute("""
            SELECT id, name FROM nodes
            WHERE type='Fenomeno'
              AND COALESCE(NULLIF(data->>'numero_bersaglio',''), NULLIF(data->>'target','')) IS NULL
            ORDER BY name
        """)
        fenomeni_senza_target = [{"id": r[0], "nome": r[1]} for r in cur.fetchall()]

        # 7. COVERAGE per disciplina: fenomeni collegati a prodotti di quel dominio
        cur.execute("""
            SELECT p.domain, COUNT(DISTINCT e.from_id) AS fenomeni_attivi, COUNT(*) AS connessioni
            FROM edges e
            JOIN nodes p ON p.id=e.to_id AND p.type='Prodotto'
            WHERE e.relation='si_manifesta_in' AND p.domain IS NOT NULL
            GROUP BY p.domain ORDER BY connessioni DESC
        """)
        coverage_disciplina = [
            {"disciplina": r[0], "fenomeni_collegati": r[1], "connessioni": r[2]}
            for r in cur.fetchall()
        ]

        # 8. prodotti per dominio (ampiezza)
        cur.execute("SELECT COALESCE(domain,'(nessuno)'), COUNT(*) FROM nodes WHERE type='Prodotto' GROUP BY domain ORDER BY COUNT(*) DESC")
        prodotti_per_dominio = [{"disciplina": r[0], "prodotti": r[1]} for r in cur.fetchall()]

        # 9. INGREDIENT COVERAGE (metrica-chiave per foto→menù):
        # % di ingredienti con almeno un arco verso un fenomeno/tecnica/prodotto.
        # Un ingrediente "coperto" = ha almeno una connessione uscente o entrante utile.
        cur.execute("SELECT COUNT(*) FROM nodes WHERE type='Ingrediente'")
        ing_totali = cur.fetchone()[0]
        cur.execute("""
            SELECT COUNT(DISTINCT n.id) FROM nodes n
            WHERE n.type='Ingrediente' AND (
                EXISTS (SELECT 1 FROM edges e WHERE e.from_id=n.id)
                OR EXISTS (SELECT 1 FROM edges e WHERE e.to_id=n.id)
            )
        """)
        ing_connessi = cur.fetchone()[0]
        # ingredienti con percorso verso un FENOMENO (coverage "forte")
        cur.execute("""
            SELECT COUNT(DISTINCT n.id) FROM nodes n
            JOIN edges e ON (e.from_id=n.id OR e.to_id=n.id)
            JOIN nodes f ON (f.id=e.from_id OR f.id=e.to_id) AND f.type='Fenomeno'
            WHERE n.type='Ingrediente'
        """)
        ing_verso_fenomeno = cur.fetchone()[0]
        ingredient_coverage = {
            "ingredienti_totali": ing_totali,
            "ingredienti_connessi": ing_connessi,
            "ingredienti_verso_fenomeno": ing_verso_fenomeno,
            "coverage_pct": round(100.0 * ing_connessi / ing_totali, 1) if ing_totali else 0,
            "coverage_forte_pct": round(100.0 * ing_verso_fenomeno / ing_totali, 1) if ing_totali else 0,
        }

        # ── MENU-READY COVERAGE ──
        # Un prodotto è "menu-ready" quando percorre il percorso completo verificato:
        # prodotto ← si_manifesta_in ← Fenomeno (con numero-bersaglio) → realizzato_da → Tecnica/Processo.
        # È la metrica che misura quanto la feature foto→menù può produrre proposte AZIONABILI,
        # non solo quante connessioni esistono. Calcolata per disciplina.
        menu_ready = {}
        try:
            cur.execute("""
                SELECT p.domain,
                       COUNT(DISTINCT p.id) AS prodotti_tot,
                       COUNT(DISTINCT CASE WHEN mr.pid IS NOT NULL THEN p.id END) AS prodotti_ready
                FROM nodes p
                LEFT JOIN (
                    -- prodotti che hanno un percorso completo fen(con target)→tecnica
                    SELECT e1.to_id AS pid
                    FROM edges e1
                    JOIN nodes f ON f.id = e1.from_id AND f.type = 'Fenomeno'
                    JOIN edges e2 ON e2.from_id = f.id AND e2.relation = 'realizzato_da'
                    JOIN nodes t ON t.id = e2.to_id AND t.type IN ('Tecnica','Processo')
                    WHERE e1.relation = 'si_manifesta_in'
                      AND COALESCE(NULLIF(f.data->>'numero_bersaglio',''), NULLIF(f.data->>'target','')) IS NOT NULL
                ) mr ON mr.pid = p.id
                WHERE p.type = 'Prodotto' AND p.domain IS NOT NULL
                GROUP BY p.domain
            """)
            for dom, tot, ready in cur.fetchall():
                menu_ready[dom] = {
                    "prodotti": tot,
                    "menu_ready": ready,
                    "pct": round(100.0 * ready / tot, 1) if tot else 0,
                }
        except Exception:
            pass

        # ── LONGEVITÀ (Exploration Depth + Deep-Connectivity Score) ──
        # Misura la PROFONDITÀ RAMIFICATA di ogni fenomeno: quante ramificazioni
        # attive ha (errori, tecniche, strumenti, connessioni concettuali).
        # È la metrica dell'"inesauribilità": un fenomeno con molte ramificazioni
        # può essere esplorato per mesi. Un pozzo, non una biblioteca.
        # Exploration Depth per fenomeno = errori + tecniche + strumenti + ponti.
        # Deep-Connectivity Score globale = media di (errori+strumenti+ponti) per fenomeno.
        longevita = {}
        try:
            # per ogni fenomeno conto le ramificazioni per tipo di relazione
            cur.execute("""
                SELECT f.id, f.name, f.domain,
                    COUNT(*) FILTER (WHERE e.relation='fallisce_come')     AS errori,
                    COUNT(*) FILTER (WHERE e.relation='realizzato_da')     AS tecniche,
                    COUNT(*) FILTER (WHERE e.relation='controllato_con')   AS strumenti,
                    COUNT(*) FILTER (WHERE e.relation IN ('governato_da','sfrutta','unifica','spiega')) AS ponti
                FROM nodes f
                LEFT JOIN edges e ON e.from_id = f.id
                WHERE f.type='Fenomeno'
                GROUP BY f.id, f.name, f.domain
            """)
            righe = cur.fetchall()
            n_fen = len(righe)
            somma_expl = 0        # exploration depth totale
            somma_dcs = 0         # (errori+strumenti+ponti) totale, per il DCS
            con_errori = 0        # fenomeni con almeno 1 errore
            con_tecnica = 0
            distribuzione = {"core": 0, "secondary": 0, "passive": 0}  # per classe di profondità
            fen_poveri = []       # fenomeni con 0-1 ramificazioni (candidati a stratificazione)
            for fid, nome, dom, err, tec, strum, ponti in righe:
                expl = err + tec + strum + ponti   # exploration depth del fenomeno
                somma_expl += expl
                somma_dcs += err + strum + ponti
                if err > 0: con_errori += 1
                if tec > 0: con_tecnica += 1
                # classe di profondità (soglie da OpenAI: core 5-8, secondary 3-5, passive 1-3)
                if expl >= 5:   distribuzione["core"] += 1
                elif expl >= 3: distribuzione["secondary"] += 1
                else:           distribuzione["passive"] += 1
                if expl <= 1:
                    fen_poveri.append({"id": fid, "nome": nome, "dominio": dom, "ramificazioni": expl})
            longevita = {
                "fenomeni_analizzati": n_fen,
                "exploration_depth_media": round(somma_expl / n_fen, 2) if n_fen else 0,
                "deep_connectivity_score": round(somma_dcs / n_fen, 2) if n_fen else 0,
                "dcs_soglia_target": 3.5,
                "fenomeni_con_errori": con_errori,
                "fenomeni_con_errori_pct": round(100.0 * con_errori / n_fen, 1) if n_fen else 0,
                "fenomeni_con_tecnica": con_tecnica,
                "distribuzione_profondita": distribuzione,
                "fenomeni_poveri": sorted(fen_poveri, key=lambda x: x["ramificazioni"])[:30],
            }
        except Exception:
            pass

        cur.close(); _release_conn(conn)

        # SCORE sintetico per disciplina: combina ampiezza (prodotti) e profondità (connessioni)
        prod_map = {d["disciplina"]: d["prodotti"] for d in prodotti_per_dominio}
        conn_map = {d["disciplina"]: d["connessioni"] for d in coverage_disciplina}
        fen_map = {d["disciplina"]: d["fenomeni_collegati"] for d in coverage_disciplina}
        discipline = sorted(set(list(prod_map.keys()) + list(conn_map.keys())))
        score = []
        for d in discipline:
            if d == "(nessuno)": continue
            prodotti = prod_map.get(d, 0)
            connessioni = conn_map.get(d, 0)
            fenomeni = fen_map.get(d, 0)
            # densità applicativa: connessioni per prodotto (quanto è "spiegato" ogni prodotto)
            dens_app = round(connessioni / prodotti, 2) if prodotti else 0
            score.append({
                "disciplina": d,
                "prodotti": prodotti,              # ampiezza
                "fenomeni_collegati": fenomeni,    # profondità (varietà)
                "connessioni": connessioni,        # profondità (densità)
                "densita_applicativa": dens_app,   # connessioni/prodotto
            })
        score.sort(key=lambda x: x["connessioni"], reverse=True)

        return jsonify({
            "ok": True,
            "sintesi": {
                "nodi_totali": n_nodi,
                "archi_totali": archi_totali,
                "densita_grafo": densita,
                "nodi_per_tipo": nodi_per_tipo,
            },
            "score_per_disciplina": score,
            "ingredient_coverage": ingredient_coverage,
            "menu_ready_coverage": menu_ready,
            "longevita": longevita,
            "archi_per_relazione": archi_per_relazione,
            "buchi": {
                "fenomeni_senza_prodotti": fenomeni_orfani,
                "fenomeni_senza_numero_bersaglio": fenomeni_senza_target,
            },
            "dettaglio_nodi_per_disciplina": per_dominio,
        })
    except Exception as e:
        try: conn.rollback(); _release_conn(conn)
        except Exception: pass
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/admin/collega-orfani", methods=["POST","GET"])
def admin_collega_orfani():
    """Collega i fenomeni orfani ai prodotti (relazione si_manifesta_in).
    Gli archi sono definiti nel codice (non SQL da fuori = sicuro). Idempotente.
    /admin/collega-orfani?gruppo=bar"""
    import os as _os, json as _json
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    gruppo = request.args.get("gruppo", "bar")

    # Archi definiti nel codice: (fenomeno, prodotto, target, causa)
    ARCHI = {
        "bar": [
            ("fen-batch-cocktail","prod-negroni","diluizione 20-25% da replicare · acqua vol×0.22 · T <4°C","Il batch pre-diluito replica la diluizione dello stir: senza acqua aggiunta il drink risulta troppo forte"),
            ("fen-batch-cocktail","prod-manhattan","diluizione 20-25% · shelf life 2-3 sett a <4°C","Manhattan in batch: la diluizione va pre-calcolata perché non c'è il ghiaccio a scioglierla al momento"),
            ("fen-clarificazione-cocktail","prod-sour","agar 0.3-0.5g/L · NTU <10 · perdita aromi <5%","Il sour clarificato diventa limpido mantenendo l'acidità: l'agar intrappola le particelle"),
            ("fen-clarificazione-cocktail","prod-daiquiri","agar 0.3-0.5g/L · gel 4°C · NTU <10","Daiquiri clarificato: la gel filtration rimuove la torbidità del lime mantenendo il profilo aromatico"),
            ("fen-ghiaccio-cocktail","prod-old-fashioned","stirring 30-45s · diluizione 15-18% · T -4/-6°C","L'Old Fashioned si mescola: il ghiaccio raffredda e diluisce lentamente fino al punto di equilibrio"),
            ("fen-ghiaccio-cocktail","prod-drink-freddo","shake 10-15s diluizione 20-25% · stir 30-45s 15-18%","Shaking vs stirring determinano diluizione e temperatura finali diverse: il ghiaccio è l'ingrediente invisibile"),
            ("fen-texture-agents","prod-whiskey-sour","albume 2-3cl · dry shake 10-15s · aquafaba 3-4cl","Il Whiskey Sour con albume: il dry shake denatura le proteine creando la schiuma stabile"),
            ("fen-texture-agents","prod-sour","albume 2-3cl · xantano 0.1-0.3g/L · glicerina 5-10ml/L","Gli agenti di texture danno corpo e schiuma al sour: albume per la foam, xantano per la viscosità"),
            ("fen-cold-brew","prod-caffe","rapporto 1:8 concentrato / 1:15 pronto · macinatura grossa · 12-24h · pH 5.2-6.3","Il cold brew estrae a freddo per 12-24h: meno acidità e amaro rispetto all'estrazione a caldo"),
            ("fen-estrazione-polifenoli","prod-bitter","macerazione 7-21 giorni · T 25-28°C · IPT 50-80","Il bitter estrae polifenoli e principi amari dalle botaniche per macerazione idroalcolica"),
            ("fen-estrazione-polifenoli","prod-vino-rosso","macerazione 7-21 giorni · antociani >200 mg/L · IPT 50-80","La macerazione delle bucce nel vino rosso estrae antociani (colore) e tannini (struttura)"),
        ],
        "pasticceria": [
            ("fen-crema-pasticcera","prod-creme-pasticcera","T finale 82-85°C · amido 80-100g/L · tuorli 6-8/L · gelatinizza da 62°C","La crema pasticcera coagula i tuorli e gelatinizza l'amido: sotto 82°C resta liquida, sopra 85°C stracci"),
            ("fen-ganache","prod-ganache","panna/cioccolato 1:1 morbida · 1:2 soda · T panna 80-85°C","La ganache è un'emulsione: la panna calda scioglie il cioccolato e il grasso si disperde nell'acqua"),
            ("fen-meringa","prod-meringa","zucchero/albume 2:1 · italiana 118-121°C · svizzera 45-50°C · pH 4-5","La meringa è schiuma proteica: lo zucchero stabilizza l'albume montato, l'acido abbassa il pH per la stabilità"),
            ("fen-montatura-panna","prod-panna-montata","grasso >35% · T panna 4-6°C · non oltre 80% volume","La panna monta solo fredda e con grasso >35%: le bolle d'aria sono stabilizzate dai globuli di grasso"),
            ("fen-pasta-frolla","prod-biscotti","burro 50-60% (sablée) · riposo 30-60 min 4°C","La frolla impermeabilizza il glutine col burro: più grasso = più friabile, il riposo rilassa la maglia"),
            ("fen-temperaggio-cioccolato","prod-cioccolato-temperato","fondente 31-32°C · latte 29-30°C · bianco 28-29°C","Il temperaggio cristallizza il burro di cacao nella forma beta stabile: lucido, croccante, che non fiorisce"),
            ("fen-zucchero-cottura","prod-caramello","palline 112-115°C · hard crack 149-154°C · caramello 160-180°C","Gli stadi di cottura dello zucchero dipendono dalla temperatura: ogni soglia dà una consistenza diversa"),
            ("fen-souffle","prod-choux","T forno 170-180°C · 12-15 min · neve ferma","Il soufflé sale per l'aria nella montata proteica che si espande col calore: apri il forno e collassa"),
            ("fen-gelificazione","prod-creme-brulee","gelatina 6-12g/L · agar 2-5g/L · pectina HM 5-15g/L · pH <3.5","La gelificazione crea un reticolo che intrappola il liquido: ogni gelificante ha dosi e temperature proprie"),
            ("fen-laminazione","prod-sfoglia","T burro 14-16°C · strati 27-55 · riposo 20-30 min 4°C","La laminazione alterna strati di pasta e burro: il vapore li separa in cottura creando la sfogliatura"),
        ],
        "bakery": [
            ("fen-idratazione-impasto","prod-ciabatta","ciabatta 75-85% · focaccia genovese bassa 55-70% (regge fossette e olio) · focaccia alta/in teglia 75-90% · farina W>300","L'idratazione determina la struttura: più acqua = alveolatura più aperta, ma serve farina forte. «Focaccia» è una famiglia: la genovese bassa sta più asciutta, l'alta/teglia molto più idratata"),
            ("fen-maglia-glutinica","prod-pane-madre","W 280-350 · P/L 0.5-0.8 · idratazione 65-80%","La maglia glutinica trattiene i gas della lievitazione: si sviluppa con l'impasto e l'idratazione corretta"),
            ("fen-poolish-biga","prod_lievito_madre","poolish 1:1 · 0.1-0.3% lievito · 8-16h 18-20°C","I pre-fermentati sviluppano aromi e forza prima dell'impasto finale: poolish liquido, biga solida"),
            ("fen-sale-impasto","prod-impasto","1.8-2.2% su farina · mai sul lievito · Aw ~0.97","Il sale rinforza il glutine e regola la fermentazione: a contatto diretto disidrata e uccide il lievito"),
            ("fen-enzimi-farina","prod_farina_frumento","Falling Number 280-350s · proteina 11-14% · amilasi 150-300 FU","Gli enzimi della farina (amilasi, proteasi) determinano panificabilità: il Falling Number li misura"),
            ("fen-shelf-life-pane","prod-pane-conservazione","Aw fresco 0.96-0.97 · shelf life 2-4 giorni · muffe <0.8","Il pane raffermma per retrogradazione dell'amido; l'Aw alta favorisce le muffe: sono due degradi diversi"),
            ("fen-lievitazione","prod-focaccia","raddoppio 1-2h a 24°C · madre 3-5h a 28°C","La lievitazione produce CO₂ che gonfia l'impasto: tempo e temperatura governano il raddoppio"),
            ("fen-crosta","prod-baguette","crosta 160-220°C · vapore primi 12-15 min · colore L* 60-70","La crosta si forma per Maillard + gelatinizzazione superficiale: il vapore iniziale ritarda e migliora la doratura"),
        ],
        "gelateria": [
            ("fen-bilanciamento-gelato","fis_gelato_base","zuccheri 180-220g/kg · grassi 60-110g/kg · solidi 380-420g/kg · PAC 280-320","Il bilanciamento del mix determina cremosità e spatolabilità: zuccheri, grassi e solidi vanno in equilibrio"),
            ("fen-pac-gelateria","prod-gelato-cioccolato","PAC 250-350/kg · congelamento -6.25/-8.75°C · servizio -11/-13°C","Il Potere Anticongelante degli zuccheri decide a che temperatura il gelato resta spatolabile"),
            ("fen-sorbetto","fis_sorbet_base","zuccheri 26-32% · residuo secco 30-36% · PAC 26-30 · frutta 40-60%","Il sorbetto si bilancia senza grassi: gli zuccheri fanno da anticongelante e da struttura"),
            ("fen-overrun-controllo","prod-stracciatella","overrun artigianale 20-35% · T uscita -6/-8°C","L'overrun è l'aria incorporata: troppo poca = gelato duro, troppa = gelato gommoso e povero"),
            ("fen-stabilizzanti-gelato","prod-semifreddo","stabilizzanti 3-8g/kg · carruba 0.2-0.5g/kg · emulsionanti 2-5g/kg","Gli stabilizzanti legano l'acqua libera e impediscono i cristalli di ghiaccio grandi: struttura più liscia"),
        ],
        "birra": [
            ("fen-isomerizzazione-luppolo","prod-birra-ipa","lager 8-15 IBU · IPA 40-100 IBU · BU/GU 0.5-1.0","L'isomerizzazione degli alfa-acidi del luppolo in bollitura crea l'amaro: gli IBU lo misurano"),
            ("fen-efficienza-birra","fis_beer_mash","efficienza mash 75-85% · attenuazione 70-85% · ABV=(OG-FG)×131.25","L'efficienza di birrificazione lega OG, FG e ABV: quanto zucchero estrai e quanto ne fermenti"),
            ("fen-lagering","prod-birra-lager","T 0-4°C · 4-12 settimane · diacetile <0.10 mg/L · NTU <5","Il lagering matura la birra a freddo: riassorbe il diacetile e chiarifica per precipitazione"),
            ("fen-dry-hopping","prod-birra-ipa","dry hopping 2-10g/L · T 2-12°C · 7-14 giorni","Il dry hopping aromatizza a freddo senza amaro: estrae oli essenziali del luppolo per solo aroma"),
            ("fen-fermentazione-alta-bassa","prod-birra-lager","ale 15-24°C 5-10gg · lager 4-12°C 7-14gg + lagering","Lieviti ad alta (ale) e bassa (lager) fermentazione lavorano a temperature diverse dando profili diversi"),
            ("fen-mash-enzimi","fis_beer_mash","saccarificazione 64-68°C · pH mash 5.2-5.4 · 60-90 min","Il mash attiva le amilasi che spezzano l'amido del malto in zuccheri fermentabili: la temperatura sceglie il profilo"),
            ("fen-acqua-birra","fis_beer_mash","pH mash 5.2-5.6 · calcio 50-150 mg/L · SO₄/Cl >2:1 hoppy","Il profilo dell'acqua (sali, pH) modella l'estrazione e il carattere: solfati per l'amaro, cloruri per il maltato"),
            ("fen-rifermentazione","prod-spumante-base","pressione 4.5-6.5 atm · liqueur 20-24g/L · sur lies 12+ mesi","La rifermentazione in bottiglia produce CO₂ e pressione: la spumantizzazione classica affina sui lieviti"),
        ],
        "vino": [
            ("fen-acidita-volatile","prod-vino-ossidato","AV <0.6 g/L sano · limite 1.08-1.20 g/L · soglia 0.6-0.9 g/L","L'acidità volatile (acido acetico) è un difetto: sopra soglia dà sentori di aceto e smalto"),
            ("fen-affinamento-vino","prod-vino-rosso","micro-ossigenazione 1-2 mg/L/anno · T 12-15°C · umidità 70-80%","L'affinamento in bottiglia è evoluzione riduttiva: micro-ossigeno lento che ammorbidisce e complessa"),
            ("fen-solforosa","prod_vino_bianco","SO₂ libero 25-35 mg/L · molecolare 0.5-0.8 mg/L · pH 3.2-3.4","La solforosa protegge da ossidazione e microbi: la frazione molecolare (dipende dal pH) è quella attiva"),
            ("fen-brett","prod-vino-rosso","4-EP <230 μg/L · 4-EG <33 μg/L · SO₂ molecolare >0.5 mg/L","Il Brettanomyces produce fenoli volatili (sentori di stalla, cerotto): la solforosa lo previene"),
            ("fen-maturazione-legno","prod-vino-rosso","barrique 6-18 mesi · O₂ 20-40 mL/L/anno · tannini eluibili","La maturazione in legno cede tannini e aromi e permette micro-ossigenazione controllata"),
        ],
        "caffetteria": [
            ("fen-tostatura-caffe","prod-caffe-tostato","primo crack 196-205°C · sviluppo 12-20% · riposo 7-14gg","La tostatura sviluppa gli aromi via Maillard e caramellizzazione: il primo crack segna l'inizio dello sviluppo"),
            ("fen-water-recipe-caffe","prod-espresso","TDS 75-250 mg/L · Ca 50-75 · Mg 10-30 · alcalinità 40-75","La ricetta dell'acqua governa l'estrazione: minerali e alcalinità cambiano cosa e quanto si estrae"),
            ("fen-temperatura-latte","prod-espresso","T finale 60-65°C · mai sopra 70°C · aria +20-30% · pH 6.6-6.8","La montatura del latte incorpora aria e denatura le proteine: sopra 70°C sa di cotto e la schiuma collassa"),
        ],
        "cucina": [
            ("fen-brasatura","prod-carne-sousvide","T 80-85°C · 2-4h · collagene da 68°C · rosolatura >140°C","La brasatura converte il collagene in gelatina a bassa temperatura e lunga cottura: carne che si sfalda"),
            ("fen-brodo-fondo","prod-brodo","T 85-95°C sobbollire · pollo 3-4h · vitello 6-8h · gelatina >2%","Il brodo estrae collagene e gelatina dalle ossa a lungo sobbollire: mai bollire o diventa torbido"),
            ("fen-cottura-sous-vide","prod-sousvide","pollo 63°C×4h · manzo 57°C×2h · pesce 52-55°C×30min","Il sous-vide cuoce a temperatura esatta e costante: il cuore raggiunge il target senza superarlo"),
            ("fen-salamoia","prod-carne-stagionata","salamoia 5-8% sale · pollo 4-12h · dry brine 12-24h","La salamoia idrata e insaporisce per osmosi e denatura le proteine: carne più succosa in cottura"),
        ],
    }
    archi = ARCHI.get(gruppo, [])
    if gruppo == "all":
        archi = [a for lst in ARCHI.values() for a in lst]
    if not archi:
        return jsonify({"errore": f"gruppo '{gruppo}' non definito", "gruppi": list(ARCHI.keys()) + ["all"]}), 400
    try:
        conn = _get_conn(); cur = conn.cursor()
        inseriti, saltati, mancanti = 0, 0, []
        for fen, prod, target, causa in archi:
            # verifica che entrambi i nodi esistano
            cur.execute("SELECT COUNT(*) FROM nodes WHERE id IN (%s,%s)", (fen, prod))
            if cur.fetchone()[0] != 2:
                mancanti.append({"fenomeno": fen, "prodotto": prod})
                continue
            cur.execute("""
                INSERT INTO edges (from_id, to_id, relation, data)
                VALUES (%s, %s, 'si_manifesta_in', %s)
                ON CONFLICT (from_id, to_id, relation) DO NOTHING
            """, (fen, prod, _json.dumps({"target": target, "causa": causa})))
            if cur.rowcount > 0: inseriti += 1
            else: saltati += 1
        conn.commit(); cur.close(); _release_conn(conn)
        return jsonify({"ok": True, "gruppo": gruppo, "inseriti": inseriti,
                        "gia_presenti": saltati, "nodi_mancanti": mancanti})
    except Exception as e:
        try: conn.rollback(); _release_conn(conn)
        except Exception: pass
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/admin/collega-tecniche", methods=["POST","GET"])
def admin_collega_tecniche():
    """Collega i fenomeni bar alle tecniche (relazione realizzato_da).
    Archi definiti nel codice = sicuro. Idempotente. Ogni arco ha una nota causale.
    /admin/collega-tecniche?gruppo=bar"""
    import os as _os, json as _json
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    gruppo = request.args.get("gruppo", "bar")

    # (fenomeno, tecnica, nota) — abbinamenti tecnici verificati sui dati reali
    ARCHI_TEC = {
        "bar": [
            ("fen-diluizione","tec-shake","Lo shake diluisce del 20-28% raffreddando a -4/-6°C"),
            ("fen-diluizione","tec-stir","Lo stir diluisce del 15-22%, più controllato dello shake"),
            ("fen-ghiaccio-cocktail","tec-shake","Il ghiaccio nello shake: 10-15s, diluizione 20-25%"),
            ("fen-ghiaccio-cocktail","tec-stir","Il ghiaccio nello stir: 30-45s, diluizione 15-18%"),
            ("fen-batch-cocktail","tec-stir","Il batch replica la diluizione dello stir pre-calcolata"),
            ("fen-clarificazione-cocktail","tec-milk-punch","Milk punch: clarificazione al latte, NTU finale <10"),
            ("fen-clarificazione-cocktail","tec-chiarifica","Chiarifica con agar 0.3-0.5g/L, gel a 4°C"),
            ("fen-fat-washing","tec-fat-washing-tecnica","Fat washing: ratio grasso/spirito 1:4-1:6, contatto 20-25°C"),
            ("fen-infusione","tec-macerazione","Infusione/macerazione: fredda 24-72h o calda 50-60°C"),
            ("fen-cold-brew","tec-macerazione","Cold brew: macerazione a freddo prolungata 12-24h"),
            ("fen-estrazione-polifenoli","tec-macerazione","Estrazione polifenoli per macerazione 7-21 giorni"),
            ("fen-texture-agents","tec-shake","Dry shake 10-15s per la schiuma proteica (albume/aquafaba)"),
            ("fen-pressione","tec-carbonatazione-tecnica","Carbonatazione: 2-4 bar per i sodati custom"),
            ("fen-rifermentazione","tec-carbonatazione-tecnica","Rifermentazione: pressione 4.5-6.5 atm in bottiglia"),
            ("fen-chiarificazione","tec-chiarifica","Chiarifica e stabilizzazione: NTU <5 brillante, <1 cristallino"),
            ("fen-isomerizzazione-luppolo","tec-mash","Isomerizzazione in bollitura del mash: 8-100 IBU secondo stile"),
            ("fen-dry-hopping","tec-dry-hopping-tecnica","Dry hopping 2-10g/L a freddo 2-12°C per 7-14 giorni"),
            ("fen-lagering","tec-lagerizzazione","Lagerizzazione: maturazione a freddo 0-4°C, 4-12 settimane"),
            ("fen-fermentazione-alta-bassa","tec-lagerizzazione","Bassa fermentazione (lager) matura a freddo"),
            ("fen-macerazione" if False else "fen-maturazione-legno","tec-macerazione","Maturazione ed estrazione dal legno per contatto prolungato"),
            ("fen-fermentazione-acetica","tec-fermentazione-lattica","Fermentazione acetica: processo fermentativo controllato (5-8% acido acetico)"),
            ("fen-malolattica","tec-fermentazione-lattica","Malolattica: conversione acido malico→lattico"),
            ("fen-solubilita","tec-cottura-zucchero","Solubilità zuccheri: sciroppi (saccarosio 200g/100ml a 20°C)"),
            ("fen-cristallizzazione-ghiaccio","tec-shake","Cristallizzazione del ghiaccio in miscelazione: cristalli <50 micron"),
        ],
        "pasticceria": [
            ("fen-temperaggio-cioccolato","tec-temperaggio","Temperaggio: cristallizzazione beta stabile del burro di cacao (fondente 31-32°C)"),
            ("fen-meringa","tec-montatura","Meringa: montatura dell'albume in schiuma proteica stabile"),
            ("fen-montatura-panna","tec-montatura","Montatura panna: incorporazione d'aria stabilizzata dai grassi (panna >35%)"),
            ("fen-souffle","tec-montatura","Soufflé: montata proteica che si espande col calore in forno"),
            ("fen-zucchero-cottura","tec-cottura-zucchero","Stadi di cottura dello zucchero: dal filo (112°C) al caramello (160-180°C)"),
            ("fen-gelificazione","tec-gelificazione-agar","Gelificazione: reticolo che intrappola il liquido (gelatina/agar/pectina)"),
            ("fen-ganache","tec-emulsione","Ganache: emulsione grasso-acqua tra cioccolato e panna"),
            ("fen-emulsione","tec-emulsione","Emulsione: dispersione stabile di due fasi immiscibili"),
            ("fen-crema-pasticcera","tec-montatura","Crema pasticcera: coagulazione controllata dei tuorli con amido"),
            ("fen-pasta-frolla","tec-impasto","Pasta frolla: impasto che impermeabilizza il glutine col burro"),
            ("fen-caramellizzazione","tec-cottura-zucchero","Caramellizzazione: pirolisi degli zuccheri sopra i 160°C"),
            ("fen-cristallizzazione","tec-temperaggio","Cristallizzazione controllata (burro di cacao, zuccheri)"),
            ("fen-montaggio","tec-montatura","Montaggio/overrun: incorporazione d'aria controllata"),
            ("fen-gelatinizzazione","tec-cottura-zucchero","Gelatinizzazione dell'amido: rigonfiamento in acqua calda (62-70°C)"),
        ],
        "caffetteria": [
            ("fen-estrazione-caffe","tec-estrazione-espresso","Estrazione espresso: 9 bar, TDS/EY nel range corretto"),
            ("fen-tostatura-caffe","tec-mash" if False else "tec-croccante","Tostatura: sviluppo aromatico via Maillard fino al primo crack (196-205°C)"),
            ("fen-temperatura-latte","tec-vaporizzazione-latte","Vaporizzazione del latte: montatura a 60-65°C, mai sopra 70°C"),
            ("fen-water-recipe-caffe","tec-pour-over","Water recipe: mineralità e pH dell'acqua per l'estrazione filtro"),
            ("fen-maillard-controllo","tec-croccante","Maillard: reazione di imbrunimento controllata per temperatura"),
        ],
        "birra": [
            ("fen-mash-enzimi","tec-mash","Saccarificazione del mash: enzimi amilasici a 64-68°C"),
            ("fen-amilolisi","tec-mash","Amilolisi: le amilasi spezzano l'amido in zuccheri fermentabili"),
            ("fen-efficienza-birra","tec-mash","Efficienza: quanto zucchero si estrae nel mash (75-85%)"),
            ("fen-fermentazione-lattica","tec-fermentazione-lattica","Fermentazione lattica: acidificazione controllata (sour/lambic)"),
        ],
        "vino": [
            ("fen-ossidazione","tec-macerazione","Ossidazione controllata in macerazione/affinamento"),
            ("fen-tannini","tec-macerazione","Estrazione tannini per macerazione delle bucce"),
        ],
    }
    archi = ARCHI_TEC.get(gruppo, [])
    if gruppo == "all":
        archi = [a for lst in ARCHI_TEC.values() for a in lst]
    if not archi:
        return jsonify({"errore": f"gruppo '{gruppo}' non definito", "gruppi": list(ARCHI_TEC.keys())}), 400
    try:
        conn = _get_conn(); cur = conn.cursor()
        inseriti, saltati, mancanti = 0, 0, []
        for fen, tec, nota in archi:
            cur.execute("SELECT COUNT(*) FROM nodes WHERE id IN (%s,%s)", (fen, tec))
            if cur.fetchone()[0] != 2:
                mancanti.append({"fenomeno": fen, "tecnica": tec}); continue
            cur.execute("""
                INSERT INTO edges (from_id, to_id, relation, data)
                VALUES (%s, %s, 'realizzato_da', %s)
                ON CONFLICT (from_id, to_id, relation) DO NOTHING
            """, (fen, tec, _json.dumps({"nota": nota})))
            if cur.rowcount > 0: inseriti += 1
            else: saltati += 1
        conn.commit(); cur.close(); _release_conn(conn)
        return jsonify({"ok": True, "gruppo": gruppo, "inseriti": inseriti,
                        "gia_presenti": saltati, "nodi_mancanti": mancanti})
    except Exception as e:
        try: conn.rollback(); _release_conn(conn)
        except Exception: pass
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/admin/collega-errori", methods=["POST","GET"])
def admin_collega_errori():
    """Collega gli Errori ai Fenomeni (relazione fallisce_come). Archi nel codice, idempotente.
    È il cuore della longevità/ritenzione: l'utente col problema al banco risale al fenomeno.
    /admin/collega-errori?gruppo=bar"""
    import os as _os, json as _json
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    gruppo = request.args.get("gruppo", "bar")

    # (fenomeno, errore, sintomo/nota diagnostica)
    ARCHI_ERR = {
        "bar": [
            ("fen-acidita","err-sour-piatto","Sour piatto: acidità troppo bassa, manca tensione (pH sopra range)"),
            ("fen-acidita","err-sour-squilibrato","Sour squilibrato: rapporto acido/zucchero fuori bilanciamento"),
            ("fen-diluizione","err-drink-annacquato","Drink annacquato: diluizione eccessiva (shake troppo lungo o ghiaccio bagnato)"),
            ("fen-diluizione","err-stirred-acquoso","Stirred acquoso: diluizione oltre il 22% (stir troppo lungo)"),
            ("fen-ghiaccio-cocktail","err-stirred-caldo","Stirred non abbastanza freddo: tempo di stir insufficiente o ghiaccio piccolo"),
            ("fen-ghiaccio-cocktail","err-collins-acquoso","Collins acquoso: ghiaccio che fonde troppo, diluizione non controllata"),
            ("fen-pressione","err-collins-piatto","Collins/Spritz piatto: carbonatazione persa (pressione insufficiente o servizio lento)"),
            ("fen-pressione","err-bevanda-scarica","Bevanda scarica: volumi di CO2 sotto target (2-4 bar)"),
            ("fen-cold-brew","err-caffe-acido","Caffè acido/sottoestratto: estrazione a freddo troppo breve o macinatura troppo grossa"),
        ],
    }
    archi = ARCHI_ERR.get(gruppo, [])
    if gruppo == "all":
        archi = [a for lst in ARCHI_ERR.values() for a in lst]
    if not archi:
        return jsonify({"errore": f"gruppo '{gruppo}' non definito", "gruppi": list(ARCHI_ERR.keys())+["all"]}), 400
    try:
        conn = _get_conn(); cur = conn.cursor()
        inseriti, saltati, mancanti = 0, 0, []
        for fen, err, nota in archi:
            cur.execute("SELECT COUNT(*) FROM nodes WHERE id IN (%s,%s)", (fen, err))
            if cur.fetchone()[0] != 2:
                mancanti.append({"fenomeno": fen, "errore": err}); continue
            cur.execute("""
                INSERT INTO edges (from_id, to_id, relation, data)
                VALUES (%s, %s, 'fallisce_come', %s)
                ON CONFLICT (from_id, to_id, relation) DO NOTHING
            """, (fen, err, _json.dumps({"sintomo": nota})))
            if cur.rowcount > 0: inseriti += 1
            else: saltati += 1
        conn.commit(); cur.close(); _release_conn(conn)
        return jsonify({"ok": True, "gruppo": gruppo, "inseriti": inseriti,
                        "gia_presenti": saltati, "nodi_mancanti": mancanti})
    except Exception as e:
        try: conn.rollback(); _release_conn(conn)
        except Exception: pass
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/admin/collega-ponti", methods=["POST","GET"])
def admin_collega_ponti():
    """Crea i PONTI TRASVERSALI tra fenomeni di discipline diverse che condividono
    la stessa fisica/chimica (relazione 'unifica'). Sono il motore della longevità:
    l'utente scopre che una legge che usa nei cocktail governa anche la pasticceria.
    Ogni ponte ha la spiegazione scientifica del legame. /admin/collega-ponti"""
    import os as _os, json as _json
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403

    # (fenomeno_A, fenomeno_B, legge_condivisa) — i 6 ponti su cui OpenAI+Gemini convergono.
    # Ogni ponte è bidirezionale concettualmente ma lo inseriamo come arco 'unifica'.
    PONTI = [
        # 1. CRIOSCOPIA: bar ↔ gelateria
        ("fen-crioscopia","fen-bilanciamento-gelato",
         "Abbassamento crioscopico: la stessa legge che regola la spatolabilità del gelato (PAC, punto di congelamento -6/-9°C) governa la texture dei frozen cocktail e la fusione del ghiaccio da miscelazione."),
        # 2. OSMOSI: cucina/fermentati ↔ pasticceria/canditura
        ("fen-osmosi","fen-salamoia",
         "Pressione osmotica: la stessa legge che estrae l'acqua vegetale nella salamoia (2-3%) e nella fermentazione lattica governa la canditura della frutta e lo sciroppo osmotico dei grandi lievitati."),
        # 3. EMULSIONE: cucina ↔ pasticceria ↔ bar
        ("fen-emulsione","fen-fat-washing",
         "Stabilità dell'emulsione: la frazione olio critica (67-80%) che fa impazzire una maionese è la stessa legge della ganache e del fat washing nei cocktail strutturati."),
        # 4. MAILLARD: cucina ↔ caffè ↔ birra
        ("fen-maillard-controllo","fen-tostatura-caffe",
         "Reazione di Maillard: zuccheri riducenti + amminoacidi col calore secco. Unisce la crosta della bistecca, la tostatura del caffè specialty e i malti scuri della birra."),
        # 5. IDROCOLLOIDI/AGAR: bar/chiarificazioni ↔ pasticceria/gel
        ("fen-gelificazione","fen-clarificazione-cocktail",
         "Reticolazione idrocolloidale: l'agar allo 0.3-0.5% che chiarifica un cocktail (gel filtration) è lo stesso processo che stabilizza un gel specchio in pasticceria."),
        # 6. AMILASI: bakery ↔ birra
        ("fen-enzimi-farina","fen-mash-enzimi",
         "Attività amilasica: alfa e beta-amilasi che scompongono l'amido in zuccheri fermentabili. Lega il riposo del poolish/biga al mash (ammostamento) del birraio."),
    ]
    try:
        conn = _get_conn(); cur = conn.cursor()
        inseriti, saltati, mancanti = 0, 0, []
        for a, b, legge in PONTI:
            cur.execute("SELECT COUNT(*) FROM nodes WHERE id IN (%s,%s)", (a, b))
            if cur.fetchone()[0] != 2:
                mancanti.append({"A": a, "B": b}); continue
            cur.execute("""
                INSERT INTO edges (from_id, to_id, relation, data)
                VALUES (%s, %s, 'unifica', %s)
                ON CONFLICT (from_id, to_id, relation) DO NOTHING
            """, (a, b, _json.dumps({"legge_condivisa": legge})))
            if cur.rowcount > 0: inseriti += 1
            else: saltati += 1
        conn.commit(); cur.close(); _release_conn(conn)
        return jsonify({"ok": True, "inseriti": inseriti, "gia_presenti": saltati, "nodi_mancanti": mancanti})
    except Exception as e:
        try: conn.rollback(); _release_conn(conn)
        except Exception: pass
        return jsonify({"errore": _testo_errore(e)}), 500


# ── CARTA DEI VINI PER CATEGORIE (il canovaccio del sommelier) ──
@bp.route("/v1/carta-vini")
def carta_vini_endpoint():
    """Ritorna la carta dei vini organizzata per categoria (rossi corposi, bianchi freschi,
    bollicine, ecc.) con profilo e abbinamenti. Il canovaccio per costruire la carta."""
    try:
        from carta_vini import CARTA_VINI
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500
    categoria = request.args.get("categoria", "").strip()
    if categoria and categoria in CARTA_VINI:
        return jsonify({"categoria": categoria, "dettaglio": CARTA_VINI[categoria]})
    # tutta la carta, sintetica
    return jsonify({
        "categorie": list(CARTA_VINI.keys()),
        "carta": CARTA_VINI,
        "nota": "Carta dei vini per categorie — canovaccio del sommelier. Usa ?categoria=... per una sola.",
    })


# ── DIALOGO VINO ↔ MENU: dato un piatto/ingrediente, suggerisci la categoria di vino ──
@bp.route("/v1/vino-per-piatto")
def vino_per_piatto():
    """Dato un piatto o ingrediente-chiave, suggerisce quali categorie di vino dialogano,
    col perché scientifico. Il ponte tra la carta dei vini e il menu dello chef."""
    piatto = (request.args.get("piatto", "") or request.args.get("q", "")).strip().lower()
    if not piatto:
        return jsonify({"errore": "specifica ?piatto=..."}), 400
    try:
        from carta_vini import CARTA_VINI
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500
    # regole di dialogo: parole-chiave del piatto -> categorie di vino adatte
    REGOLE = [
        (["brasato", "selvaggina", "cinghiale", "arrosto", "stracotto", "cervo", "cacciagione", "manzo", "bistecca", "fiorentina", "costata"], ["Rossi corposi"]),
        (["ragù", "lasagne", "pasta al forno", "agnello", "arrosticini", "carne", "polpette", "spezzatino", "ossobuco", "maiale", "salsiccia"], ["Rossi medi", "Rossi corposi"]),
        (["pizza", "salumi", "prosciutto", "pancetta", "tortellini", "carbonara", "amatriciana", "gricia", "cacio e pepe"], ["Rossi medi", "Bollicine"]),
        (["pesce", "crudo", "ostrica", "vongole", "frutti di mare", "gambero", "branzino", "orata", "sushi", "sashimi", "tartare", "salmone", "tonno", "spigola", "cozze", "polpo", "calamaro", "acciughe", "sarde"], ["Bianchi freschi", "Bollicine"]),
        (["fritto", "frittura", "tempura", "paranza", "fish and chips", "supplì", "arancini"], ["Bollicine", "Bianchi freschi"]),
        (["mozzarella", "burrata", "formaggio fresco", "latticini", "caprese", "stracciatella"], ["Bianchi freschi", "Bollicine"]),
        (["risotto", "zuppa", "crema", "cremoso", "vellutata", "carbonara", "pasta"], ["Bianchi strutturati", "Bianchi freschi"]),
        (["formaggio stagionato", "pecorino", "parmigiano", "erborinato", "gorgonzola", "taleggio"], ["Rossi corposi", "Dolci e da meditazione"]),
        (["dolce", "torta", "cioccolato", "pasticceria", "cantucci", "crostata", "tiramisu", "tiramisù", "panna cotta", "cheesecake", "gelato", "semifreddo", "profiterole", "babà", "baba", "cannolo", "sfogliatella", "millefoglie", "zabaione", "mousse", "budino", "dessert"], ["Dolci e da meditazione", "Bollicine"]),
        (["aperitivo", "stuzzichini", "antipasti", "tapas"], ["Bollicine", "Bianchi freschi"]),
        (["insalata", "verdure", "verdura", "vegetariano", "vegano", "contorno", "ortaggi"], ["Bianchi freschi", "Bollicine"]),
        (["piccante", "speziato", "curry", "pad thai", "thai", "messicano", "tacos", "chili", "indiano", "harissa", "wasabi"], ["Bianchi freschi", "Bollicine"]),
        (["pollo", "tacchino", "coniglio", "carne bianca", "vitello", "cotoletta"], ["Rossi medi", "Bianchi strutturati"]),
    ]
    categorie_suggerite = []
    for chiavi, categorie in REGOLE:
        if any(k in piatto for k in chiavi):
            for c in categorie:
                if c not in categorie_suggerite:
                    categorie_suggerite.append(c)
    if not categorie_suggerite:
        # default onesto: NON rossi a caso. Suggerisco versatili e dichiaro l'incertezza.
        categorie_suggerite = ["Bianchi freschi", "Rossi medi", "Bollicine"]  # versatili, coprono più stili
    # costruisci la risposta con i vini di quelle categorie
    suggerimenti = []
    for cat in categorie_suggerite[:3]:
        dati = CARTA_VINI.get(cat, {})
        vini = dati.get("vini", [])
        suggerimenti.append({
            "categoria": cat,
            "descrizione": dati.get("descrizione", ""),
            # dove_comprarlo: [] finche' LINK_NEGOZI_ATTIVI e' spenta (default)
            "vini_consigliati": [{"nome": v["nome"], "territorio": v["territorio"], "perche": v["perche"],
                                  "dove_comprarlo": _link_vino_birra(v["nome"], "vino")} for v in vini[:3]],
        })
    out = {
        "piatto": piatto,
        "categorie_in_dialogo": categorie_suggerite,
        "suggerimenti": suggerimenti,
        "nota": "Il vino dialoga col piatto: l'acidità pulisce il grasso, il tannino sgrassa, la bollicina rinfresca il fritto.",
    }
    tutti_link = [l for sg in suggerimenti for v in sg["vini_consigliati"] for l in v["dove_comprarlo"]]
    out.update(_campi_link_negozi(tutti_link, request.args.get("lang", "it")))
    return jsonify(out)


# ── PONTI TRA DISCIPLINE (il dialogo della Bibbia) ──
@bp.route("/v1/birra-per-piatto")
def birra_per_piatto_endpoint():
    """Dato un piatto, suggerisce le categorie di birra che dialogano, col perché."""
    piatto = (request.args.get("piatto", "") or request.args.get("q", "")).strip()
    if not piatto:
        return jsonify({"errore": "specifica ?piatto=..."}), 400
    try:
        from dialogo_discipline import birra_per_piatto
        return jsonify({"piatto": piatto, "birre_in_dialogo": birra_per_piatto(piatto),
                        "nota": "La birra dialoga col piatto: l'amaro del luppolo taglia il grasso, il malto richiama la Maillard."})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/dolce-per-menu", methods=["GET", "POST"])
def dolce_per_menu_endpoint():
    """Chiusura del menu (#250): dato il carattere del menu, suggerisce come chiuderlo."""
    menu = ""
    if request.method == "POST":
        d = request.get_json(force=True) or {}
        voci = d.get("voci", [])
        # da lista voci (stringhe o oggetti) ricavo il carattere del menu
        nomi = [v if isinstance(v,str) else v.get("nome","") for v in voci]
        menu = d.get("menu") or ", ".join(nomi)
    else:
        menu = (request.args.get("menu", "") or request.args.get("q", "")).strip()
    menu = (menu or "").strip()
    if not menu:
        return jsonify({"errore": "specifica il menu (voci o ?menu=...)"}), 400
    try:
        from dialogo_discipline import dolce_per_menu
        return jsonify({"menu": menu, "dessert_consigliato": dolce_per_menu(menu)})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/creativita-bar/<spirito>")
def creativita_bar_endpoint(spirito):
    """Dato un distillato, dà spunti per CREARE nuove ricette (il canovaccio del barman creativo)."""
    try:
        from dialogo_discipline import distillato_creativita
        d = distillato_creativita(spirito)
        if not d:
            return jsonify({"errore": f"distillato '{spirito}' non in archivio", "disponibili": ["gin", "rum", "whisky", "tequila", "vodka", "cognac"]}), 404
        return jsonify(d)
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/menu/costruisci", methods=["POST"])
def menu_costruisci():
    """MENU BUILDER VERO: da ingredienti → VOCI DI MENU reali (non il triangolo di connessioni).
    Per ogni piatto realizzabile con gli ingredienti dati, restituisce nome, ingredienti, tecnica,
    e il perché scientifico. Riusa la mappa piatti canonici + il motore di generazione ricette.
    Body: {ingredienti:[nomi], disciplina?:'cucina', max?:5}"""
    body = request.json or {}
    ingredienti = [x.strip().lower() for x in (body.get("ingredienti") or []) if x and x.strip()]
    disc_filtro = (body.get("disciplina") or "").strip()
    max_voci = min(int(body.get("max", 5)), 8)
    if len(ingredienti) < 1:
        return jsonify({"errore": "servi almeno 1 ingrediente", "voci": []}), 400
    try:
        import mappa_piatti
    except Exception as e:
        return jsonify({"errore": _testo_errore(e), "voci": []}), 500

    # 1) trova i piatti realizzabili con questi ingredienti (match sulla firma)
    piatti = mappa_piatti.tutti_i_piatti()
    if disc_filtro:
        piatti = [p for p in piatti if (p.get("disc") or "cucina") == disc_filtro]
    scored = []
    for p in piatti:
        firma = [x.lower() for x in p.get("firma", [])]
        if not firma:
            continue
        n_match = sum(1 for t in ingredienti if any(t in f or f in t for f in firma))
        if n_match >= 1:
            scored.append((n_match, p))
    scored.sort(key=lambda x: -x[0])
    candidati = [p for _, p in scored[:max_voci]]

    if not candidati:
        return jsonify({"ingredienti": ingredienti, "voci": [],
                        "nota": "Nessun piatto noto con questi ingredienti. Prova ad aggiungerne altri."})

    # 2) per ogni candidato, prova a recuperare la ricetta GIÀ generata (veloce), o dà la scheda base
    voci = []
    try:
        conn = _get_conn(); cur = conn.cursor()
        import re, unicodedata
        def _slug(nome):
            s = unicodedata.normalize("NFKD", nome.lower()).encode("ascii","ignore").decode()
            return re.sub(r"[^a-z0-9]+","-",s).strip("-")[:40]
        for p in candidati:
            nome = p["nome"]; disc = p.get("disc") or "cucina"
            rid = f"ric-gen-{_slug(nome)}"
            cur.execute("""SELECT nome, ingredienti, tecniche, fenomeni, punto_critico, descrizione
                           FROM ricette WHERE id=%s OR lower(nome)=lower(%s) LIMIT 1""", (rid, nome))
            row = cur.fetchone()
            if row:
                import json as _j
                def _load(x):
                    if isinstance(x, (list, dict)): return x
                    try: return _j.loads(x) if x else []
                    except: return []
                ingr = _load(row[1]); tec = _load(row[2]); fen = _load(row[3])
                voci.append({
                    "piatto": row[0],
                    "nome": row[0],
                    "disciplina": disc,
                    "ingredienti": [i.get("nome") if isinstance(i, dict) else i for i in ingr][:8],
                    "tecnica": (tec[0].get("nome") if tec and isinstance(tec[0], dict) else (tec[0] if tec else "")),
                    "fenomeni": [f.get("nome") if isinstance(f, dict) else f for f in fen][:2],
                    "perche": row[4] or (row[5] or "")[:140],
                    "pronta": True
                })
            else:
                # ricetta non ancora generata: dò la scheda-base dalla mappa (nome + firma + area)
                voci.append({
                    "piatto": nome,
                    "nome": nome,
                    "disciplina": disc,
                    "ingredienti": p.get("firma", [])[:8],
                    "tecnica": "",
                    "fenomeni": [],
                    "perche": f"Piatto {('tipico ' + p.get('area','')) if p.get('area') else 'classico'}. Ricetta scientifica in generazione.",
                    "pronta": False
                })
        _release_conn(conn)
    except Exception as e:
        return jsonify({"errore": _testo_errore(e), "voci": []}), 500

    # ── CREAZIONI INEDITE: dagli abbinamenti aromatici del grafo ──
    # DISATTIVATE al lancio (feature flag). Il grafo Ahn ranking-per-composti propone gli
    # abbinamenti OVVI (nocciola-cioccolato), non gli inediti veri: fa brutta figura e abbassa
    # la fiducia nella parte scientifica. Il codice resta per una v2 con novelty score
    # (molecole × distanza culinaria / frequenza). Per riattivare: FLAG_INEDITE = True.
    FLAG_INEDITE = False
    creazioni_inedite = []
    if FLAG_INEDITE:
      try:
        from builder import _abbinamenti_ingrediente
        db_ab = carica_grafo()
        # per ogni ingrediente, trovo il partner (tra gli altri dati) con più composti condivisi
        migliori_coppie = []
        for i, ing in enumerate(ingredienti):
            ab = _abbinamenti_ingrediente(db_ab, ing, max_n=40)
            for a in ab:
                partner = (a.get("ingrediente") or "").lower()
                overlap = a.get("overlap", 0)
                # il partner è un altro ingrediente della lista?
                for altro in ingredienti[i+1:]:
                    if altro.lower() in partner or partner in altro.lower():
                        migliori_coppie.append((overlap, ing, altro))
        # ordino per composti condivisi (più alto = abbinamento più forte)
        migliori_coppie.sort(key=lambda x: -x[0])
        viste = set()
        for overlap, a, b in migliori_coppie[:2]:
            chiave = tuple(sorted([a.lower(), b.lower()]))
            if chiave in viste or overlap < 20:
                continue
            viste.add(chiave)
            creazioni_inedite.append({
                "piatto": f"Creazione: {a.capitalize()} e {b}",
                "nome": f"Creazione: {a.capitalize()} e {b}",
                "disciplina": disc_filtro or "cucina",
                "ingredienti": [a, b],
                "tecnica": "",
                "fenomeni": [],
                "perche": f"Abbinamento inedito: {a} e {b} condividono {int(overlap)} composti aromatici. "
                          f"Non è un piatto classico — è una creazione suggerita dalla chimica. "
                          f"Tocca 'genera' per la ricetta completa.",
                "pronta": False,
                "inedita": True,
                "composti_condivisi": int(overlap)
            })
      except Exception:
        pass  # se la scoperta inedita fallisce, il menu coi classici resta valido

    return jsonify({
        "ingredienti": ingredienti,
        "voci": voci,
        "creazioni_inedite": creazioni_inedite,
        "totale": len(voci),
        "nota": "Voci di menu realizzabili con i tuoi ingredienti, con la scienza dietro ogni piatto."
                + (" In fondo, creazioni inedite suggerite dagli abbinamenti molecolari." if creazioni_inedite else "")
    })


# ── FOOD COST DI UNA RICETTA (grammature reali × prezzi ISMEA) ──
_PREZZI_FC = {
    "manzo":8.50,"vitello":9.20,"maiale":4.80,"agnello":9.80,"pollo":2.90,"tacchino":3.20,"coniglio":5.50,
    "prosciutto crudo":14.00,"prosciutto cotto":8.50,"salame":9.00,"pancetta":6.50,"mortadella":5.20,
    "speck":13.00,"bresaola":18.00,"guanciale":8.00,"nduja":12.00,
    "salmone":12.00,"tonno":15.00,"branzino":14.00,"orata":12.00,"baccala":9.00,"baccalà":9.00,
    "gamberi":16.00,"gambero":16.00,"cozze":3.50,"vongole":6.00,"acciughe":5.00,"polpo":8.00,"calamaro":7.00,
    "pomodoro":1.20,"pomodori":1.20,"pomodori pelati":1.40,"melanzana":1.50,"melanzane":1.50,"zucchina":1.30,
    "zucchine":1.30,"peperone":2.00,"carota":0.80,"cipolla":0.90,"aglio":3.50,"patata":0.70,"patate":0.70,
    "spinaci":2.50,"rucola":3.00,"finocchio":1.20,"carciofo":2.80,"asparagi":4.50,"funghi":3.50,
    "champignon":3.50,"porcini":18.00,"basilico":12.00,"prezzemolo":8.00,
    "limone":1.50,"arancia":1.20,"fragola":4.00,"pesca":2.50,"mela":1.20,"pera":1.50,"uva":2.00,"lime":3.00,
    "latte":0.95,"panna":2.80,"panna fresca":2.80,"burro":5.50,"mozzarella":6.50,"mozzarella di bufala":8.50,
    "parmigiano":12.00,"parmigiano reggiano":12.00,"pecorino":9.00,"pecorino romano":9.00,"ricotta":4.50,
    "ricotta salata":7.00,"gorgonzola":10.00,"provola":7.00,"provolone":8.00,
    "farina":0.85,"farina 00":0.85,"farina integrale":1.20,"semola":1.00,"semola rimacinata":1.00,
    "riso":2.80,"riso carnaroli":3.20,"riso basmati":2.50,"farro":2.00,"pasta":1.20,"spaghetti":1.20,
    "rigatoni":1.20,"bucatini":1.30,"impasto":1.00,"impasto pizza":1.00,"pane":2.50,
    "olio":7.50,"olio extravergine":7.50,"olio di girasole":2.50,"olio evo":7.50,
    "gin":15.00,"vodka":10.00,"rum":11.00,"whisky":18.00,"tequila":18.00,"cognac":30.00,
    "vino rosso":3.50,"vino bianco":3.00,"prosecco":4.50,"vino":3.20,
    "pepe":15.00,"pepe nero":15.00,"cannella":12.00,"zafferano":1500.00,"vaniglia":200.00,"sale":0.50,
    "zucchero":1.20,"miele":8.00,"uova":3.00,"uovo":3.00,"tuorli":4.50,"tuorlo":4.50,"albume":2.50,
    "cioccolato":8.00,"cioccolato fondente":8.00,"cacao":9.00,"caffe":18.00,"caffè":18.00,
    "mascarpone":6.00,"savoiardi":4.00,"lievito":5.00,"peperoncino":10.00,"olive":6.00,"cozze":3.50,
}

def _prezzo_kg(nome):
    """Prezzo €/kg: prima dai NODI del grafo (prezzo_kg, 659 ingredienti), poi ISMEA come fallback."""
    n = (nome or "").lower().strip()
    if not n: return None
    # 1. cerca il prezzo sul NODO del grafo (fonte primaria: i prezzi assegnati agli ingredienti)
    try:
        from db import carica_grafo
        _db = carica_grafo()
        import json as _jp
        _rr = _db.execute("""SELECT data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                             AND LOWER(name) LIKE LOWER(?) AND (data->>'prezzo_kg') IS NOT NULL
                             ORDER BY LENGTH(name) ASC LIMIT 1""", (f"%{n}%",)).fetchall()
        if _rr:
            _dd = _rr[0]["data"] if hasattr(_rr[0],"keys") else _rr[0][0]
            _dd = _dd if isinstance(_dd, dict) else (_jp.loads(_dd) if _dd else {})
            _pk = _dd.get("prezzo_kg")
            if _pk: return float(_pk)
    except Exception:
        pass
    # 2. fallback: tabella ISMEA statica
    if n in _PREZZI_FC: return _PREZZI_FC[n]
    best = None; best_len = 0
    for k, v in _PREZZI_FC.items():
        if (k in n or n in k) and len(k) > best_len:
            best = v; best_len = len(k)
    return best

def _parse_qta(q, unita=""):
    """Converte quantità in kg (o litri). '400'+'g' -> 0.4. 'q.b.' -> None.
    Gestisce anche i pezzi: '4 pz' di uova/tuorli -> peso stimato."""
    import re
    s = str(q or "").lower().strip()
    if not s or "q.b" in s or "qb" in s: return None
    m = re.search(r"(\d+[.,]?\d*)", s)
    if not m: return None
    val = float(m.group(1).replace(",", "."))
    # PR food-cost-piatto: spazio davanti, sennò l'unità «g» passata a parte non era riconosciuta
    # (" g" non sta in "g 3") e sotto i 10 g la dose spariva: basilico 3 g, sale 2 g → «senza dose».
    u = " " + (unita or "").lower() + " " + s
    # pezzi: uovo ~55g, tuorlo ~18g (gestiti a monte col nome)
    if "pz" in u or "pezz" in u or " n" in u:
        return ("pz", int(val))  # segnalo che è in pezzi
    if "kg" in u or "litr" in u or " l" in u: return val
    if "mg" in u: return val / 1_000_000
    if " cl" in u: return val / 100
    if "ml" in u or " g" in u or "gr" in u or "grammi" in u: return val / 1000
    return val / 1000 if val >= 10 else None

# peso medio per pezzo di ingredienti contati a unità (kg)
_PESO_PEZZO = {"uovo": 0.055, "uova": 0.055, "tuorlo": 0.018, "tuorli": 0.018,
               "albume": 0.033, "limone": 0.10, "lime": 0.07, "arancia": 0.20,
               "cipolla": 0.15, "patata": 0.15, "pomodoro": 0.12, "melanzana": 0.25}

@bp.route("/v1/ricetta/<rid>/food-cost")
def ricetta_food_cost(rid):
    """Calcola il FOOD COST di una ricetta: grammature reali × prezzi ISMEA.
    ?prezzo_vendita=12 per avere anche il food cost %. Fonte prezzi: ISMEA 2024-2025 (orientativi)."""
    from db import carica_grafo
    db = carica_grafo()
    import json as _j
    rows = db.execute("SELECT nome, ingredienti, porzioni FROM ricette WHERE id=%s", (rid,)).fetchall()
    if not rows:
        return jsonify({"errore": "ricetta non trovata"}), 404
    row = rows[0]
    nome = row["nome"] if hasattr(row, "keys") else row[0]
    ingr_raw = row["ingredienti"] if hasattr(row, "keys") else row[1]
    porzioni_raw = row["porzioni"] if hasattr(row, "keys") else row[2]
    try:
        porzioni = int(re.search(r"\d+", str(porzioni_raw)).group()) if porzioni_raw else 4
    except Exception:
        porzioni = 4
    ingredienti = ingr_raw if isinstance(ingr_raw, list) else (_j.loads(ingr_raw) if ingr_raw else [])

    voci = []; costo_totale = 0.0; mancanti = 0
    for i in ingredienti:
        if not isinstance(i, dict):
            continue
        nome_i = i.get("nome", "")
        qta = i.get("quantita", "") or i.get("quantità", "")
        unita = i.get("unita", "") or i.get("unità", "")
        kg = _parse_qta(qta, unita)
        # se è in pezzi, converto col peso medio dell'ingrediente
        if isinstance(kg, tuple) and kg[0] == "pz":
            n_pezzi = kg[1]
            nome_low = nome_i.lower()
            peso_u = None
            for k, v in _PESO_PEZZO.items():
                if k in nome_low or nome_low in k:
                    peso_u = v; break
            kg = n_pezzi * peso_u if peso_u else None
        prezzo_kg = _prezzo_kg(nome_i)
        if kg is not None and prezzo_kg is not None:
            costo = round(kg * prezzo_kg, 2)
            costo_totale += costo
            voci.append({"ingrediente": nome_i, "quantita": f"{qta} {unita}".strip(),
                         "prezzo_kg": prezzo_kg, "costo": costo})
        else:
            motivo = "prezzo non in ISMEA" if prezzo_kg is None else "quantità q.b."
            voci.append({"ingrediente": nome_i, "quantita": f"{qta} {unita}".strip(),
                         "costo": None, "nota": motivo})
            if prezzo_kg is None: mancanti += 1

    costo_totale = round(costo_totale, 2)
    costo_porzione = round(costo_totale / porzioni, 2) if porzioni else costo_totale
    out = {
        "ricetta": nome, "porzioni": porzioni,
        "costo_totale_ingredienti": costo_totale,
        "costo_per_porzione": costo_porzione,
        "voci": voci, "ingredienti_senza_prezzo": mancanti,
        "fonte": "ISMEA 2024-2025 (prezzi all'ingrosso orientativi)",
        "nota": "Stima orientativa. Per il food cost reale usa i prezzi del tuo fornitore."
    }
    pv = request.args.get("prezzo_vendita")
    if pv:
        try:
            pv = float(pv)
            fc_pct = round(100 * costo_porzione / pv, 1) if pv > 0 else None
            out["prezzo_vendita"] = pv
            out["food_cost_percentuale"] = fc_pct
            out["giudizio"] = ("ottimo" if fc_pct and fc_pct <= 30 else
                               "buono" if fc_pct and fc_pct <= 35 else
                               "alto" if fc_pct and fc_pct <= 45 else "troppo alto")
            out["margine_lordo"] = round(pv - costo_porzione, 2)
        except Exception:
            pass
    return jsonify(out)


# ── DRINK COST (per i cocktail: dosi in ml × prezzi distillati/ingredienti) ──
_PREZZI_BAR = {  # €/litro per i liquidi da bar (in aggiunta a _PREZZI_FC)
    "gin": 15.00, "vodka": 10.00, "rum": 11.00, "rum bianco": 10.00, "rum scuro": 12.00,
    "whisky": 18.00, "whiskey": 18.00, "bourbon": 16.00, "tequila": 18.00, "mezcal": 25.00,
    "cognac": 30.00, "brandy": 18.00, "grappa": 12.00,
    "vermouth": 9.00, "vermouth rosso": 9.00, "vermouth dry": 9.00, "vermut": 9.00,
    "bitter": 14.00, "campari": 14.00, "aperol": 12.00, "amaro": 15.00,
    "triple sec": 12.00, "cointreau": 22.00, "curacao": 14.00, "maraschino": 20.00,
    "prosecco": 4.50, "spumante": 5.00, "champagne": 25.00, "vino bianco": 3.00, "vino rosso": 3.50,
    "succo di limone": 2.00, "succo di lime": 3.00, "succo d'arancia": 1.50, "succo di pompelmo": 2.50,
    "sciroppo di zucchero": 3.00, "sciroppo": 4.00, "soda": 0.80, "tonica": 1.50, "acqua tonica": 1.50,
    "ginger beer": 2.50, "cola": 1.20, "caffè": 6.00, "espresso": 6.00, "latte": 0.95,
    "albume": 3.00, "bianco d'uovo": 3.00, "angostura": 40.00, "bitters": 40.00,
}

def _prezzo_litro_bar(nome):
    n = (nome or "").lower().strip()
    _prep = _costo_litro_preparazione(nome)
    if _prep is not None: return _prep
    if n in _PREZZI_BAR: return _PREZZI_BAR[n]
    best = None; best_len = 0
    for k, v in _PREZZI_BAR.items():
        if (k in n or n in k) and len(k) > best_len:
            best = v; best_len = len(k)
    if best is not None: return best
    # fallback sui prezzi food (per ingredienti tipo frutta)
    return _prezzo_kg(nome)

@bp.route("/v1/drink-cost", methods=["POST"])
def drink_cost():
    """Calcola il DRINK COST di un cocktail: dosi in ml × prezzi (distillati, mixer, ecc.).
    Body: {nome, ingredienti:[{nome, ml}], prezzo_vendita?}. Fonte prezzi: medi di distribuzione."""
    body = request.json or {}
    nome = body.get("nome", "Cocktail")
    ingredienti = body.get("ingredienti", []) or []
    if not ingredienti:
        return jsonify({"errore": "servono gli ingredienti con le dosi in ml"}), 400
    voci = []; costo_totale = 0.0; mancanti = 0
    for i in ingredienti:
        if not isinstance(i, dict): continue
        nome_i = i.get("nome", "")
        ml = i.get("ml") or i.get("quantita") or 0
        try: ml = float(str(ml).replace(",", "."))
        except Exception: ml = 0
        prezzo_l = _prezzo_litro_bar(nome_i)
        if ml > 0 and prezzo_l is not None:
            costo = round((ml / 1000) * prezzo_l, 3)
            costo_totale += costo
            voci.append({"ingrediente": nome_i, "ml": ml, "prezzo_litro": prezzo_l, "costo": round(costo, 2)})
        else:
            voci.append({"ingrediente": nome_i, "ml": ml, "costo": None,
                         "nota": "prezzo non disponibile" if prezzo_l is None else "dose mancante"})
            if prezzo_l is None: mancanti += 1
    costo_totale = round(costo_totale, 2)
    out = {"drink": nome, "costo_ingredienti": costo_totale, "voci": voci,
           "ingredienti_senza_prezzo": mancanti,
           "fonte": "Prezzi medi di distribuzione (orientativi)",
           "nota": "Stima orientativa. Aggiungi ghiaccio/guarnizione e usa i prezzi del tuo fornitore per il dato reale."}
    pv = body.get("prezzo_vendita")
    if pv:
        try:
            pv = float(pv)
            pct = round(100 * costo_totale / pv, 1) if pv > 0 else None
            out["prezzo_vendita"] = pv
            out["drink_cost_percentuale"] = pct
            out["giudizio"] = ("ottimo" if pct and pct <= 20 else "buono" if pct and pct <= 25 else
                               "alto" if pct and pct <= 35 else "troppo alto")
            out["margine_lordo"] = round(pv - costo_totale, 2)
        except Exception:
            pass
    return jsonify(out)


# ── GENERATORE RICETTE ASINCRONO (evita il timeout 30s di Railway) ──
import threading as _threading
import uuid as _uuid
_JOBS_RICETTE = {}   # fallback in-memory (se il DB non è disponibile)

def _ensure_jobs_table():
    """Tabella job condivisa tra i worker (il dizionario in memoria non è visibile ad altri worker)."""
    try:
        conn = _get_conn(); cur = conn.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS jobs_ricette (
            job_id TEXT PRIMARY KEY, stato TEXT, risultato JSONB, creato_il TIMESTAMP DEFAULT NOW())""")
        conn.commit(); cur.close(); _release_conn(conn)
    except Exception:
        pass

def _job_set(job_id, stato, risultato=None):
    try:
        conn = _get_conn(); cur = conn.cursor()
        cur.execute("""INSERT INTO jobs_ricette (job_id, stato, risultato) VALUES (%s,%s,%s::jsonb)
                       ON CONFLICT (job_id) DO UPDATE SET stato=EXCLUDED.stato, risultato=EXCLUDED.risultato""",
                    (job_id, stato, json.dumps(risultato) if risultato is not None else None))
        conn.commit(); cur.close(); _release_conn(conn)
    except Exception:
        _JOBS_RICETTE[job_id] = {"stato": stato, "risultato": risultato}

def _job_get(job_id):
    try:
        conn = _get_conn(); cur = conn.cursor()
        cur.execute("SELECT stato, risultato FROM jobs_ricette WHERE job_id=%s", (job_id,))
        r = cur.fetchone(); cur.close(); _release_conn(conn)
        if r:
            return {"stato": r[0], "risultato": r[1]}
    except Exception:
        pass
    return _JOBS_RICETTE.get(job_id)

def _pulisci_job_vecchi():
    """Rimuove i job più vecchi di 15 minuti."""
    try:
        conn = _get_conn(); cur = conn.cursor()
        cur.execute("DELETE FROM jobs_ricette WHERE creato_il < NOW() - INTERVAL '30 minutes'")
        conn.commit(); cur.close(); _release_conn(conn)
    except Exception:
        pass

def _genera_in_background(job_id, richiesta, disciplina, salva, token):
    """Gira in un thread separato: genera la ricetta e mette il risultato nel job."""
    try:
        from builder import genera_ricetta
        from db import carica_grafo
        db = carica_grafo()
        risultato = genera_ricetta(db, richiesta, disciplina=disciplina, lang="it")
        # verifica anti-eresie (leggera)
        try:
            from verificatore_ricette import verifica_ricetta
            verifica = verifica_ricetta(risultato.get("nome", ""), risultato.get("ingredienti", []))
            risultato["_verifica"] = verifica
            if not verifica.get("ok"):
                risultato["_bloccata"] = True
        except Exception:
            pass
        _job_set(job_id, "pronto", risultato)
    except Exception as e:
        _job_set(job_id, "errore", {"errore": _testo_errore(e)})

# Tetti giornalieri di /v1/genera-ricetta-async (costanti: si cambiano qui, nessuna variabile
# d'ambiente). Per IP vale per TUTTA la rete: colleghi sullo stesso wifi (o clienti dello stesso
# operatore mobile dietro un IP condiviso) si sommano. Scelta da confermare dal revisore (PR #804).
_TETTO_GEN_GIORNO = 30      # generazioni al giorno per device (X-Device-Id, o IP se manca)
_TETTO_GEN_GIORNO_IP = 30   # generazioni al giorno per IP del client (utils.ip_client)

_MSG_CAP_NON_VERIFICABILE = "Servizio momentaneamente non disponibile, riprova tra poco."


def _cap_generazioni_ok(device_id, limite=30):
    """Anti-abuso: max <limite> generazioni AI al giorno per chiave. Conta su tabella leggera.
    Ritorna True se sotto il limite (può generare), False se l'ha superato, None se il
    conteggio NON è riuscito (DB giù): chi chiama deve RIFIUTARE (fail-closed, revisore 19/12)."""
    if not device_id:
        return True
    conn = None
    try:
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS gen_cap (
            device_id TEXT, giorno DATE DEFAULT CURRENT_DATE, n INTEGER DEFAULT 0,
            PRIMARY KEY (device_id, giorno))""")
        cur.execute("""INSERT INTO gen_cap (device_id, giorno, n) VALUES (%s, CURRENT_DATE, 1)
                       ON CONFLICT (device_id, giorno) DO UPDATE SET n = gen_cap.n + 1
                       RETURNING n""", (device_id,))
        n = cur.fetchone()[0]
        conn.commit(); cur.close(); _release_conn(conn)
        return n <= limite
    except Exception as e:
        # solo il tipo di errore: il messaggio del driver può contenere i parametri (device, IP)
        print(f"[GEN-CAP] conteggio non riuscito ({type(e).__name__}): generazione rifiutata", flush=True)
        try:
            if conn is not None:
                _release_conn(conn)
        except Exception:
            pass
        return None  # fail-closed: senza conteggio non si spende AI


def _chiave_cap_ip():
    """Chiave del tetto giornaliero per IP del client (utils.ip_client: X-Real-IP dell'edge, mai
    X-Forwarded-For a sinistra; IPv6 per rete /64). Nella tabella gen_cap l'IP NON va in chiaro:
    si salva un'impronta SHA-256 (16 caratteri). È un dato pseudonimo, non anonimo."""
    import hashlib as _hl
    from utils import ip_client, _chiave_ip
    return "ip:" + _hl.sha256(_chiave_ip(ip_client()).encode()).hexdigest()[:16]


def _tetto_generazioni_giorno():
    """Tetto giornaliero delle generazioni di ricette (PR #804), UNICO per /v1/genera-ricetta-async
    e /v1/genera-ricetta sincrona (chiusura bypass B3: stessa tabella gen_cap, stesse chiavi, stessi
    valori). None = si può generare; altrimenti la risposta pronta (429 tetto, 503 fail-closed)."""
    from utils import ip_client
    # CAP GIORNALIERO ANTI-ABUSO: max 30 generazioni al giorno per device (protegge i costi API
    # da script/abuso). Un professionista vero non ne genera 30 al giorno — blocca solo gli abusi.
    # Senza X-Device-Id conta l'IP messo dall'edge (prima remote_addr = indirizzo del proxy).
    _dev_cap = device_id_valido(request.headers.get("X-Device-Id")) or ip_client() or "?"
    # Revisore 19/12: X-Device-Id lo sceglie il client e cambiarlo a ogni richiesta azzerava il
    # tetto. Ora conta ANCHE per IP del client (stesso valore, 30): vale il più restrittivo.
    if _dev_cap.startswith("ip:"):
        _dev_cap = "dev:" + _dev_cap   # un device non può usare la chiave del conto di un IP
    # Revisore 19/12 sera: fail-CLOSED. Se il conteggio non riesce (None) si rifiuta con 503.
    for _chiave, _tetto in ((_dev_cap, _TETTO_GEN_GIORNO), (_chiave_cap_ip(), _TETTO_GEN_GIORNO_IP)):
        _esito = _cap_generazioni_ok(_chiave, _tetto)
        if _esito is None:
            return jsonify({"errore": "cap_non_verificabile", "messaggio": _MSG_CAP_NON_VERIFICABILE}), 503
        if not _esito:
            return jsonify({"errore": "cap_giornaliero",
                            "messaggio": "Laboratorio saturo: hai raggiunto il limite di generazioni per oggi. Riprova domani."}), 429
    return None


@bp.route("/v1/genera-ricetta-async", methods=["POST"])
def genera_ricetta_async():
    """Avvia la generazione in background. Risponde SUBITO con job_id (202).
    Il frontend poi fa polling su /v1/genera-ricetta-stato/<job_id>. Evita il timeout Railway."""
    # Stesso limitatore e stesso budget "ricetta:" di /v1/genera-ricetta (IP da utils.ip_client()).
    from utils import entro_limite_ai_pubblico
    if not entro_limite_ai_pubblico("ricetta:"):
        return jsonify({"errore": "rate_limit", "messaggio": "Troppe generazioni. Attendi un minuto."}), 429
    _rifiuto = _tetto_generazioni_giorno()
    if _rifiuto is not None:
        return _rifiuto
    body = request.json or {}
    richiesta = (body.get("richiesta") or "").strip()
    disciplina = body.get("disciplina", "cucina")
    salva = bool(body.get("salva", False))
    token = request.headers.get("X-Token", "") or body.get("token", "")
    if not richiesta:
        return jsonify({"errore": "richiesta mancante"}), 400
    _ensure_jobs_table()
    _pulisci_job_vecchi()
    job_id = "job-" + _uuid.uuid4().hex[:12]
    _job_set(job_id, "in_corso", None)
    t = _threading.Thread(target=_genera_in_background, args=(job_id, richiesta, disciplina, salva, token), daemon=True)
    t.start()
    return jsonify({"job_id": job_id, "stato": "in_corso",
                    "messaggio": "Generazione avviata. Controlla lo stato tra qualche secondo."}), 202

@bp.route("/v1/genera-ricetta-stato/<job_id>", methods=["GET"])
def genera_ricetta_stato(job_id):
    """Polling: restituisce lo stato del job. Quando 'pronto', include la ricetta."""
    job = _job_get(job_id)
    if not job:
        # il job potrebbe non essere ancora visibile su questo worker (i job stanno nel DB ma
        # può esserci un attimo di latenza). Se il job_id ha il formato giusto, rispondo "in_corso"
        # così il frontend continua il polling invece di rompere con un 404 spurio.
        if job_id and job_id.startswith("job-"):
            return jsonify({"stato": "in_corso"})
        return jsonify({"stato": "non_trovato", "messaggio": "Job inesistente, rilancia la generazione."}), 404
    if job["stato"] == "in_corso":
        return jsonify({"stato": "in_corso"})
    if job["stato"] == "errore":
        return jsonify({"stato": "errore", "errore": (job.get("risultato") or {}).get("errore", "errore")})
    return jsonify({"stato": "pronto", "ricetta": job.get("risultato")})


# ── FAMIGLIE AROMATICHE ─────────────────────────────────────────────────────
# Raggruppa i composti di un ingrediente in famiglie aromatiche (per Ponti e Flavour Network).
_FAMIGLIE_AROMA = {
    "Agrumato": ["agrume", "agrumat", "arancio", "limone", "bergamotto", "citr", "lime"],
    "Floreale": ["floreale", "fiore", "rosa", "gelsomino", "ylang", "lavanda", "violetta"],
    "Erbaceo": ["erbaceo", "erba", "verde", "foglia", "prato"],
    "Fruttato": ["fruttato", "frutta", "mela", "pera", "pesca", "tropicale", "banana", "frutto"],
    "Legnoso": ["legno", "legnoso", "cedro", "sandalo", "resina", "picea", "pino", "balsamico"],
    "Speziato": ["speziato", "spezia", "pepe", "chiodo", "cannella", "zenzero", "hop"],
    "Terroso": ["terroso", "terra", "fungo", "muschio", "sottobosco"],
    "Dolce": ["dolce", "vaniglia", "miele", "caramello", "zucchero"],
    "Grasso/Ceroso": ["grasso", "ceroso", "cera", "oleoso", "burro"],
    "Fresco/Mentolato": ["fresco", "menta", "eucalipto", "canfora", "mentol", "balsam"],
    "Chimico/Solvente": ["solvente", "etere", "alcolico", "fusel", "medicinale", "metallico"],
    "Animale/Pungente": ["pesce", "pungente", "animale", "formaggio", "sulfureo", "zolfo"],
}

# famiglie generiche (comuni a molti ingredienti) pesano meno di quelle caratterizzanti
_FAM_PESO = {"Grasso/Ceroso": 0.4, "Chimico/Solvente": 0.4, "Dolce": 0.7}
def _famiglie_da_composti(composti):
    """Dato l'elenco composti (con 'aroma'), restituisce le famiglie aromatiche ordinate per rilevanza.
    Le famiglie caratterizzanti (Agrumato, Floreale...) pesano più di quelle generiche (Grasso/Ceroso)."""
    punteggio = {}
    for c in composti:
        aroma = (c.get("aroma", "") or "").lower()
        for fam, chiavi in _FAMIGLIE_AROMA.items():
            if any(k in aroma for k in chiavi):
                punteggio[fam] = punteggio.get(fam, 0) + _FAM_PESO.get(fam, 1.0)
    ordinate = sorted(punteggio.items(), key=lambda x: -x[1])
    return [{"famiglia": f, "rilevanza": round(n,1)} for f, n in ordinate]


@bp.route("/v1/famiglie-aromatiche/<ingrediente>")
def famiglie_aromatiche(ingrediente):
    """Le famiglie aromatiche di un ingrediente (per Ponti e Flavour Network)."""
    from flask import jsonify
    import json as _j
    try:
        # chiamo la route composti_ingrediente che ritorna un Response Flask
        resp = composti_ingrediente(ingrediente)
        # estraggo il json (resp può essere Response o tuple)
        raw = resp[0] if isinstance(resp, tuple) else resp
        data = _j.loads(raw.get_data(as_text=True)) if hasattr(raw, "get_data") else raw
        composti = data.get("composti", []) if isinstance(data, dict) else []
        if not composti:
            return jsonify({"ingrediente": ingrediente, "famiglie": [], "famiglie_principali": []})
        fam = _famiglie_da_composti(composti)
        return jsonify({"ingrediente": ingrediente, "n_composti": len(composti), "famiglie": fam,
                        "famiglie_principali": [f["famiglia"] for f in fam[:3]]})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})


@bp.route("/v1/connessioni-conta/<ingrediente>")
def connessioni_conta(ingrediente):
    """Conta le connessioni totali di un ingrediente nel grafo (per la card Ponti: 'N connessioni')."""
    from flask import jsonify
    import psycopg2 as _pg
    try:
        _c = _pg.connect(DATABASE_URL); _cur = _c.cursor()
        # trovo il nodo ingrediente (per nome, case-insensitive)
        # conto gli archi abbinamento dove l'ingrediente compare (match su ID con LIKE, come nel grafo Ahn)
        _cur.execute("""SELECT COUNT(*) FROM edges WHERE relation='abbinamento_aromatico'
                        AND (LOWER(from_id) LIKE LOWER(%s) OR LOWER(to_id) LIKE LOWER(%s))""",
                     (f"%{ingrediente}%", f"%{ingrediente}%"))
        n = _cur.fetchone()
        _cur.close(); _release_conn(_c)
        return jsonify({"ingrediente": ingrediente, "connessioni": (n[0] if n else 0)})
    except Exception as e:
        return jsonify({"ingrediente": ingrediente, "connessioni": 0, "errore": _testo_errore(e)})


@bp.route("/v1/quaderno/riepilogo")
def quaderno_riepilogo():
    """Second brain: riepilogo dell'attività dell'utente per 'Continua dove eri' e Quaderno hero.
    Aggrega ultime misure, ricette salvate, diagnosi. Robusto: salta le tabelle che non esistono."""
    from flask import request, jsonify
    from db import connessione
    device = device_id_valido(request.headers.get("X-Device-Id")) or device_id_valido(request.args.get("device"))
    out = {"misure": [], "n_misure": 0, "n_ricette": 0, "n_diagnosi": 0, "ultima_attivita": None}
    if not device:
        return jsonify(out)
    try:
        with connessione() as conn:
            cur = conn.cursor()
            # ultime misure (tabella esistente)
            try:
                cur.execute("""SELECT fenomeno, valore, unita, creato_il FROM misure_salvate
                               WHERE device_id = %s ORDER BY creato_il DESC LIMIT 5""", (device,))
                for r in cur.fetchall():
                    out["misure"].append({"fenomeno": r[0], "valore": r[1], "unita": r[2]})
                cur.execute("SELECT COUNT(*) FROM misure_salvate WHERE device_id = %s", (device,))
                out["n_misure"] = cur.fetchone()[0]
            except Exception:
                conn.rollback()
            # ricette salvate (se la tabella esiste)
            try:
                cur.execute("SELECT COUNT(*) FROM ricette_salvate WHERE device_id = %s", (device,))
                out["n_ricette"] = cur.fetchone()[0]
            except Exception:
                conn.rollback()
            # diagnosi/conversazioni salvate (se la tabella esiste)
            try:
                cur.execute("SELECT COUNT(*) FROM conversazioni_salvate WHERE device_id = %s", (device,))
                out["n_diagnosi"] = cur.fetchone()[0]
            except Exception:
                conn.rollback()
            cur.close()
    except Exception as e:
        out["errore"] = _testo_errore(e)
    return jsonify(out)


# ── CASI DEL GIORNO (frasi home rotanti) ────────────────────────────────────
_CASI_POOL = [
    {"disciplina": "panificazione", "caso": "Biga collassata dopo 14h a 24°C — che faccio?", "prompt": "La mia biga è collassata dopo 14 ore a 24°C. Come recupero?"},
    {"disciplina": "bar", "caso": "Sour troppo aspro — come ribilancio?", "prompt": "Il mio sour è troppo aspro, come ribilancio zucchero e acido?"},
    {"disciplina": "gelateria", "caso": "Gelato duro in vetrina — che sbaglio?", "prompt": "Il mio gelato esce troppo duro dalla vetrina, dove sbaglio nel bilanciamento?"},
    {"disciplina": "cucina", "caso": "Maionese impazzita — recuperarla o rifarla?", "prompt": "La mia maionese è impazzita, posso recuperarla o devo rifarla?"},
    {"disciplina": "panificazione", "caso": "Impasto che non incorda — perché?", "prompt": "Il mio impasto non incorda dopo tanto lavoro, perché e come risolvo?"},
    {"disciplina": "cucina", "caso": "Ragù troppo acido — correggo senza zucchero?", "prompt": "Il mio ragù è troppo acido, come correggo senza usare zucchero?"},
    {"disciplina": "pasticceria", "caso": "Ganache separata — come la salvo?", "prompt": "La mia ganache si è separata, come la recupero?"},
    {"disciplina": "bar", "caso": "Cocktail troppo diluito — dove sbaglio?", "prompt": "Il mio cocktail esce troppo diluito e piatto, dove sbaglio nella tecnica?"},
    {"disciplina": "caffetteria", "caso": "Espresso troppo amaro — sovraestrazione?", "prompt": "Il mio espresso è troppo amaro, è sovraestrazione? Come regolo?"},
    {"disciplina": "gelateria", "caso": "Sorbetto cristallizzato — troppo poco zucchero?", "prompt": "Il mio sorbetto è pieno di cristalli di ghiaccio, è questione di zuccheri?"},
    {"disciplina": "panificazione", "caso": "Pizza gommosa al centro — cottura o idratazione?", "prompt": "La mia pizza resta gommosa al centro, è la cottura o l'idratazione?"},
    {"disciplina": "cucina", "caso": "Bistecca grigia invece che rosa — temperatura?", "prompt": "La mia bistecca esce grigia dentro invece che rosa, sbaglio la temperatura?"},
]

@bp.route("/v1/casi-del-giorno")
def casi_del_giorno():
    """3 casi professionali a rotazione giornaliera (per la home - stimolo quotidiano)."""
    from flask import jsonify
    import datetime, hashlib
    # rotazione deterministica per giorno: stessi 3 casi per tutto il giorno, diversi ogni giorno
    oggi = datetime.date.today().isoformat()
    seed = int(hashlib.md5(oggi.encode()).hexdigest(), 16)
    n = len(_CASI_POOL)
    # scelgo 3 indici diversi partendo dal seed del giorno
    idx = [(seed + i * 7) % n for i in range(3)]
    # dedup se collisioni
    visti = []
    for i in idx:
        j = i
        while j in visti:
            j = (j + 1) % n
        visti.append(j)
    casi = [_CASI_POOL[i] for i in visti]
    return jsonify({"data": oggi, "casi": casi})


@bp.route("/v1/ponti/<ingrediente>")
def ponti_ingrediente(ingrediente):
    """Ponti cross-disciplina di un ingrediente: come dialoga con vino, pane, caffè, gelato, cocktail,
    formaggi, cucina, pasticceria. Usa gli abbinamenti del grafo + classificazione per disciplina."""
    from flask import request, jsonify
    import psycopg2 as _pg
    DISCIPLINE = {
        "vino": ["vino", "wine", "enolog"],
        "panificazione": ["pane", "pani", "impasto", "lievit", "bakery", "bread"],
        "caffè": ["caff", "coffee", "espresso"],
        "gelateria": ["gelat", "sorbet", "ice cream"],
        "cocktail": ["cocktail", "bar", "distillat", "mixolog", "drink"],
        "formaggi": ["formagg", "cheese", "latticin", "casear"],
        "cucina": ["cucina", "piatto", "carne", "pesce", "verdur", "salsa"],
        "pasticceria": ["pasticc", "dolce", "dessert", "pastry"],
    }
    REGOLE_NOME = {
        "vino": ["vino", "wine", "champagne", "prosecco", "spumante"],
        "cocktail": ["gin", "rum", "vodka", "whisky", "tequila", "bitter", "vermouth", "liquore", "amaro", "cognac", "brandy", "aperol", "campari"],
        "caffè": ["caff", "coffee", "espresso", "moka"],
        "gelateria": ["gelato", "sorbetto", "panna", "latte"],
        "formaggi": ["formagg", "cheese", "mozzarella", "parmigiano", "pecorino", "gorgonzola", "ricotta", "burrata", "cheddar", "brie"],
        "panificazione": ["farina", "lievito", "pane", "pasta", "grano", "segale", "cereale"],
        "pasticceria": ["cioccolat", "zucchero", "vaniglia", "cacao", "miele", "caramello", "marzapane"],
    }
    CUCINA_HINT = ["pomodoro", "basilico", "aglio", "cipolla", "carne", "pesce", "manzo", "pollo", "verdur", "peperone", "zucchin", "melanzana", "fungo", "carota", "sedano", "prezzemolo", "origano", "rosmarino", "salvia", "timo"]
    FRUTTA = ["mela", "pera", "fragola", "lampone", "limone", "arancia", "agrum", "pesca", "albicocca", "uva", "frutto", "mango", "ananas", "banana", "ciliegia", "lime", "mandarino", "pompelmo", "frutti"]
    try:
        _c = _pg.connect(DATABASE_URL); _cur = _c.cursor()
        _cur.execute("""SELECT n.name, n.data, (e.data->>'overlap')::numeric ov
                        FROM edges e JOIN nodes n ON (n.id = e.to_id OR n.id = e.from_id)
                        WHERE e.relation = 'abbinamento_aromatico'
                        AND (LOWER(e.from_id) LIKE LOWER(%s) OR LOWER(e.to_id) LIKE LOWER(%s))
                        AND LOWER(n.id) NOT LIKE LOWER(%s)
                        AND n.type IN ('Ingrediente','Prodotto')
                        ORDER BY ov DESC NULLS LAST LIMIT 80""",
                     (f"%{ingrediente}%", f"%{ingrediente}%", f"%{ingrediente}%"))
        righe = _cur.fetchall()
        _cur.close(); _release_conn(_c)
        # distinguo INGREDIENTI (in vista) da COMPOSTI chimici (in 'approfondisci', non eliminati)
        def _e_composto(nome):
            nl = nome.lower()
            if "(" in nome and any(x in nl for x in ["metil","etil","pirazin","aldeide","acetato","butil","propil","-ol","-one","-ale","estere"]):
                return True
            if any(nl.startswith(x) for x in ["pirazine","esteri","aldeidi","chetoni","terpeni","tioli","lattoni","fenoli"]):
                return True
            return False
        per_disc = {k: [] for k in DISCIPLINE}
        composti_disc = {k: [] for k in DISCIPLINE}  # composti stratificati per 'approfondisci'
        def _aggiungi(disc, nome, ov):
            aff = round(float(ov)) if ov else 0
            if _e_composto(nome):
                if len(composti_disc[disc]) < 5 and nome not in composti_disc[disc]:
                    composti_disc[disc].append(nome)
                return
            if len(per_disc[disc]) < 5 and nome not in [x["ingrediente"] for x in per_disc[disc]]:
                # affinità aromatica leggibile
                per_disc[disc].append({"ingrediente": nome, "affinita": aff,
                                       "affinita_label": "alta" if aff>=75 else ("media" if aff>=50 else "esplorativa")})
        for nome, data, ov in righe:
            dd = data if isinstance(data, dict) else {}
            testo = (str(dd.get("domini", "")) + " " + str(dd.get("categoria", "")) + " " +
                     str(dd.get("settore", "")) + " " + str(dd.get("applicazioni", ""))).lower()
            nl = nome.lower()
            trovato = False
            for disc, chiavi in DISCIPLINE.items():
                if any(k in testo for k in chiavi):
                    _aggiungi(disc, nome, ov); trovato = True
            for disc, chiavi in REGOLE_NOME.items():
                if any(k in nl for k in chiavi):
                    _aggiungi(disc, nome, ov); trovato = True
            if any(k in nl for k in FRUTTA):
                _aggiungi("cucina", nome, ov); _aggiungi("pasticceria", nome, ov); _aggiungi("cocktail", nome, ov); trovato = True
            if any(k in nl for k in CUCINA_HINT):
                _aggiungi("cucina", nome, ov); trovato = True
            if not trovato:
                _aggiungi("cucina", nome, ov)
        ponti = [{"disciplina": d, "abbinati": v, "composti_approfondisci": composti_disc.get(d, [])}
                 for d, v in per_disc.items() if v]
        return jsonify({"ingrediente": ingrediente, "ponti": ponti, "n_discipline": len(ponti)})
    except Exception as e:
        return jsonify({"ingrediente": ingrediente, "ponti": [], "errore": _testo_errore(e)})


@bp.route("/v1/principi")
def lista_principi():
    """Lista dei principi trasversali (le leggi fisiche di Matter) — per la sezione Principi."""
    from testo_breve import taglia   # descrizione a fine frase/parola, mai a metà parola (audit 19/12)
    from flask import jsonify
    import psycopg2 as _pg
    try:
        _c = _pg.connect(DATABASE_URL); _cur = _c.cursor()
        _cur.execute("""SELECT id, name, data FROM nodes
                        WHERE type IN ('Principio','Principle') OR id LIKE 'prin%%' OR id LIKE 'princ%%'
                        ORDER BY name""")
        righe = _cur.fetchall()
        principi = []
        for rid, nome, data in righe:
            dd = data if isinstance(data, dict) else {}
            scheda = dd.get("scheda", "")
            desc = ""; formula = ""
            if isinstance(scheda, dict):
                desc = (scheda.get("descrizione") or scheda.get("spiegazione") or scheda.get("testo") or
                        scheda.get("sintesi") or scheda.get("intro") or scheda.get("cosa") or
                        scheda.get("enunciato") or "")
                formula = scheda.get("formula", "") or scheda.get("equazione", "")
                if not desc:
                    for v in scheda.values():
                        if isinstance(v, str) and len(v) > 30:
                            desc = v; break
            elif isinstance(scheda, str):
                desc = scheda
            principi.append({
                "id": rid, "nome": nome,
                "descrizione": taglia(str(desc), 250), "formula": str(formula)[:60],
            })
        _cur.close(); _release_conn(_c)
        return jsonify({"principi": principi, "totale": len(principi)})
    except Exception as e:
        return jsonify({"principi": [], "totale": 0, "errore": _testo_errore(e)})



# ═══ GRAFO DELLE POSSIBILITA' V2 (Board #50): ruoli -> prospettive -> blueprint ═══

# Firma di ruoli (#254): dalle proprieta sensoriali derivo i RUOLI culinari
_RUOLI_DA_PROP = {
    "acido": ("acidita", "porta freschezza e taglia il grasso"),
    "grasso": ("grassezza", "da' rotondita e corpo"),
    "umami": ("umami", "profondita e sapidita"),
    "dolce": ("dolcezza", "ammorbidisce e bilancia"),
    "salato": ("sapidita", "esalta gli altri sapori"),
    "amaro": ("amaro", "contrasta e pulisce"),
    "aroma_fresco": ("freschezza aromatica", "note verdi e vive"),
    "aroma_caldo": ("aroma caldo", "note speziate e avvolgenti"),
    "corposita": ("struttura", "da' consistenza al piatto"),
    "croccante": ("croccantezza", "contrasto di texture"),
    "piccante": ("piccantezza", "calore e vivacita"),
    "termico": ("effetto termico", "sensazione rinfrescante"),
}

def _firma_ruoli(prop):
    """#254: la firma di ruoli di un ingrediente (i suoi ruoli forti, non una sola proprieta)."""
    ruoli = []
    for p, val in sorted(prop.items(), key=lambda x: -x[1]):
        if val >= 5 and p in _RUOLI_DA_PROP:
            nome_ruolo, desc = _RUOLI_DA_PROP[p]
            ruoli.append({"ruolo": nome_ruolo, "forza": val, "desc": desc, "_prop": p})
    return ruoli[:4]  # le 4 firme principali

def _ruoli_mancanti(firma_prop):
    """#253: quali RUOLI mancano al piatto (non 'cosa manca' ma 'quali ruoli')."""
    presenti = set(firma_prop)
    # un piatto equilibrato vuole: un grasso, un acido, una freschezza, una struttura/croccante
    ideali = [
        ("grasso", ["grasso"]),
        ("acido", ["acido"]),
        ("freschezza", ["aroma_fresco"]),
        ("sapidita/umami", ["umami", "salato"]),
        ("croccantezza", ["croccante"]),
    ]
    mancanti = []
    for nome, props in ideali:
        if not any(pp in presenti for pp in props):
            mancanti.append((nome, props[0]))
    return mancanti


@bp.route("/v1/possibilita/<ingrediente>", methods=["GET"])
def grafo_possibilita(ingrediente):
    """GRAFO DELLE POSSIBILITA' V2 (#263): ruoli -> prospettive -> blueprint. Contestuale (#258)."""
    from flask import request, jsonify
    import psycopg2 as _pg, json as _j
    contesto = request.args.get("contesto", "piatto")  # piatto/pizza/cocktail/dessert (#258)
    try:
        _c = _pg.connect(DATABASE_URL); _cur = _c.cursor()
        _cur.execute("""SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                        AND LOWER(name) LIKE LOWER(%s) ORDER BY (LOWER(name)=LOWER(%s)) DESC,
                        LENGTH(name) ASC LIMIT 1""", (f"%{ingrediente}%", ingrediente))
        rc = _cur.fetchone()
        if not rc:
            _cur.close(); _release_conn(_c); return jsonify({"centro": ingrediente, "prospettive": []})
        nome_c = rc[1]
        dd = rc[2] if isinstance(rc[2], dict) else (_j.loads(rc[2]) if rc[2] else {})
        prop = dd.get("proprieta", {})
        cat_c = str(dd.get("categoria","")).lower(); tipo_c = str(dd.get("tipo_base","")).lower()
        firma = _firma_ruoli(prop)
        firma_prop = [r["_prop"] for r in firma]
        mancanti = _ruoli_mancanti(firma_prop)

        # candidati (con proprieta), esclusi i parenti
        _cur.execute("""SELECT name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                        AND (data ? 'proprieta') AND name NOT LIKE '%%(%%' LIMIT 400""")
        cands = []
        for nome_i, data_i in _cur.fetchall():
            if '_' in nome_i or nome_i.lower()==nome_c.lower(): continue
            ddi = data_i if isinstance(data_i, dict) else _j.loads(data_i)
            cati = str(ddi.get("categoria","")).lower(); tipi = str(ddi.get("tipo_base","")).lower()
            if (cati and cati==cat_c) or (tipi and tipi==tipo_c): continue
            cands.append((nome_i, ddi.get("proprieta", {})))

        # candidati SENSATI per ruolo (evita 'pollo fritto' come croccante di una caprese)
        _SENSATI = {
            "grasso": ["olio extravergine","olio evo","burro","panna","mascarpone","stracciatella","olio"],
            "acido": ["limone","aceto","lime","agrumi","pomodoro","yogurt","vino bianco","verjus"],
            "aroma_fresco": ["basilico","menta","prezzemolo","erba cipollina","rucola","scorza di limone"],
            "umami": ["parmigiano","pomodoro","acciuga","funghi","prosciutto","miso","colatura"],
            "salato": ["parmigiano","pecorino","acciuga","olive","capperi","prosciutto"],
            "croccante": ["mandorla","pangrattato","pinoli","nocciola","crostini","noci","granella"],
        }
        # EQUILIBRIO (#255): per ogni ruolo mancante, il miglior ingrediente SENSATO che lo copre
        equilibrio = []
        usati = set()
        for nome_ruolo, prop_ruolo in mancanti:
            wl = _SENSATI.get(prop_ruolo, [])
            best = None; bestv = 0
            # prima cerco tra i sensati (whitelist), poi tra tutti
            # 1) scorro la whitelist IN ORDINE di preferenza; prendo il primo che ha forza >=5
            #    (cosi burro batte olio di colza a parita, perche viene prima nella lista)
            for w in wl:
                for nome_i, pi in cands:
                    if nome_i in usati: continue
                    if w not in nome_i.lower(): continue
                    v = pi.get(prop_ruolo, 0)
                    if v >= 5 and v > bestv: best = nome_i; bestv = v
                if best and bestv >= 5: break  # trovato il primo sensato buono, mi fermo
            # 2) solo se NESSUN sensato raggiunge 4, allargo a tutti (soglia 6)
            if not (best and bestv >= 4):
                best = None; bestv = 0
                for nome_i, pi in cands:
                    if nome_i in usati: continue
                    v = pi.get(prop_ruolo, 0)
                    if v > bestv: best = nome_i; bestv = v
                if bestv < 6: best = None
            if best and bestv >= 4:
                equilibrio.append({"ingrediente": best, "ruolo": nome_ruolo, "forza": bestv})
                usati.add(best)

        # BLUEPRINT — Sprint 0 #64: la vecchia logica riempiva ogni ruolo con una whitelist FISSA
        # (burro, nocciola, parmigiano...) uguale per ogni ingrediente -> cioccolato+parmigiano, osceno.
        # #372: meglio onesto che osceno. Mostro solo la base + nota "in costruzione".
        # Il blueprint vero (che dipende dall'ingrediente) arriva con la rifondazione del motore (Sprint 1-2).
        blueprint = {"base": nome_c, "_in_costruzione": True,
                     "_nota": "Il piatto embrionale e' in aggiornamento."}

        # MOTORE TRADIZIONE (#256): abbinamenti documentati (archi abbinamento_aromatico)
        tradizione = []
        try:
            _cur.execute("""SELECT DISTINCT n2.name FROM edges e JOIN nodes n2 ON n2.id=e.to_id
                           WHERE e.from_id=%s AND e.relation='abbinamento_aromatico'
                           AND n2.name NOT LIKE '%%_%%' LIMIT 6""", (rc[0],))
            tradizione = [r[0] for r in _cur.fetchall() if r[0].lower()!=nome_c.lower()][:5]
        except Exception: pass

        # MOTORE SCOPERTA (#256): composti molecolari condivisi (le sorprese, esclusi parenti e classici)
        scoperta = []
        try:
            _cur.execute("""SELECT n2.name, COUNT(*) as ov FROM edges e1
                           JOIN edges e2 ON e1.to_id=e2.to_id
                           JOIN nodes n2 ON n2.id=e2.from_id
                           WHERE e1.from_id=%s AND e1.relation='contiene_composto'
                           AND e2.relation='contiene_composto' AND e2.from_id!=%s
                           AND n2.type IN ('Ingrediente','Prodotto') AND n2.name NOT LIKE '%%_%%'
                           GROUP BY n2.name HAVING COUNT(*)>=4 ORDER BY ov DESC LIMIT 15""", (rc[0], rc[0]))
            _trad_set = set(t.lower() for t in tradizione)
            for nome_s, ov in _cur.fetchall():
                nl = nome_s.lower()
                if nl==nome_c.lower() or nl in _trad_set or '_' in nome_s: continue
                # scoperta = sorprendente: NON un classico, NON stessa categoria
                scoperta.append(nome_s)
                if len(scoperta)>=5: break
        except Exception: pass

        _cur.close(); _release_conn(_c)
        return jsonify({
            "centro": nome_c,
            "contesto": contesto,
            "firma_ruoli": [{"ruolo": r["ruolo"], "forza": r["forza"], "desc": r["desc"]} for r in firma],
            "prospettive": {
                "tradizione": tradizione,   # #256: i classici documentati
                "equilibrio": equilibrio,   # #255: cosa serve per bilanciare
                "scoperta": scoperta,       # #256: le sorprese molecolari
            },
            "blueprint": blueprint,          # #257: il piatto embrionale
            "nota": "Grafo delle Possibilita': ruoli, non ingredienti (#263)"
        })
    except Exception as e:
        return jsonify({"centro": ingrediente, "errore": _testo_errore(e)}), 500


@bp.route("/v1/flavour-network/<ingrediente>")
def flavour_network(ingrediente):
    """SPENTO (Board #64): il vecchio motore dava risultati identici e osceni (olio di colza, lardo a
    tutti gli ingredienti). #372: nessun risultato e' meglio di un risultato che rompe la fiducia.
    Il motore vero e' /v1/possibilita (in rifondazione)."""
    from flask import jsonify
    return jsonify({
        "centro": ingrediente,
        "in_aggiornamento": True,
        "messaggio": "Questa funzione e' in aggiornamento.",
        "nodi": []
    })

@bp.route("/v1/menu/analizza", methods=["POST"])
def menu_analizza():
    """Analizza un menu: equilibrio categorie, ripetizione ingredienti, food cost stimato."""
    from flask import request, jsonify
    d = request.get_json(force=True) or {}
    voci_raw = d.get("voci", [])  # puo' essere [stringa] o [{nome, ingredienti}]
    if not voci_raw:
        return jsonify({"errore": "nessuna voce nel menu"})
    # normalizzo: ogni voce diventa {nome, ingredienti:[...]}
    voci = []
    for v in voci_raw:
        if isinstance(v, str): voci.append({"nome": v, "ingredienti": []})
        elif isinstance(v, dict): voci.append({"nome": v.get("nome",""), "ingredienti": v.get("ingredienti",[]) or []})
    # conta ripetizione ingredienti
    tutti_ing = {}
    for v in voci:
        for ing in v.get("ingredienti", []):
            k = str(ing).lower().strip()
            tutti_ing[k] = tutti_ing.get(k, 0) + 1
    ripetuti = {k: n for k, n in tutti_ing.items() if n > 1}
    n_ing_totali = sum(tutti_ing.values())
    pct_ripetizione = round(len(ripetuti) / max(len(tutti_ing), 1) * 100)
    # bilanciamento: quante voci per tipo (euristica sul nome)
    tipi = {"carne": 0, "pesce": 0, "vegetariano": 0, "dolce": 0}
    CARNE = ["manzo", "pollo", "maiale", "agnello", "vitello", "carne", "salsiccia", "ragù", "ragu",
             "tacchino", "coniglio", "anatra", "faraona", "cinghiale", "capretto", "bistecca", "filetto",
             "cotoletta", "scaloppina", "arrosto", "brasato", "ossobuco", "trippa", "guanciale", "pancetta",
             "prosciutto", "speck", "salame", "hamburger", "polpette", "spezzatino", "stracotto"]
    PESCE = ["pesce", "salmone", "tonno", "gambero", "gamberi", "vongole", "cozze", "branzino", "orata",
             "polpo", "calamaro", "calamari", "spigola", "dentice", "merluzzo", "baccalà", "baccala",
             "stoccafisso", "acciuga", "acciughe", "alici", "sardine", "sgombro", "ricciola", "rombo",
             "sogliola", "triglia", "scampi", "scampo", "aragosta", "astice", "seppia", "seppie", "ostriche",
             "ostrica", "granchio", "frutti di mare", "pesce spada", "trota", "anguilla", "capesante", "crudo di mare"]
    DOLCE = ["torta", "dolce", "gelato", "tiramisu", "tiramisù", "crostata", "dessert", "cioccolato",
             "semifreddo", "panna cotta", "bavarese", "mousse", "sorbetto", "cheesecake", "cannolo",
             "babà", "baba", "profiterole", "millefoglie", "zuppa inglese", "budino", "creme caramel"]
    for v in voci:
        nl = (v.get("nome", "") + " " + " ".join(str(i) for i in v.get("ingredienti", []))).lower()
        if any(k in nl for k in DOLCE): tipi["dolce"] += 1
        elif any(k in nl for k in PESCE): tipi["pesce"] += 1
        elif any(k in nl for k in CARNE): tipi["carne"] += 1
        else: tipi["vegetariano"] += 1
    # MODIFICHE CONSIGLIATE (#249: l'analisi produce consigli, non solo punteggi)
    consigli = []
    if pct_ripetizione >= 40:
        consigli.append("Molti ingredienti si ripetono tra le voci: valuta piu' varieta' per non stancare il palato.")
    if tipi["dolce"] == 0 and len(voci) >= 3:
        consigli.append("Nessuna chiusura dolce: aggiungi un dessert o una chiusura che richiami il menu.")
    if tipi["pesce"] == 0 and tipi["carne"] >= 3:
        consigli.append("Menu sbilanciato sulla carne: una voce di pesce o vegetale allargherebbe l'offerta.")
    if tipi["vegetariano"] == 0 and len(voci) >= 4:
        consigli.append("Nessuna voce vegetariana: oggi e' spesso richiesta, valuta di aggiungerne una.")
    if not consigli:
        consigli.append("Menu ben bilanciato: buona varieta' di ingredienti e categorie.")
    return jsonify({
        "n_voci": len(voci),
        "ripetizione_ingredienti_pct": pct_ripetizione,
        "ingredienti_ripetuti": list(ripetuti.keys())[:8],
        "bilanciamento": tipi,
        "modifiche_consigliate": consigli,
        "consiglio": ("Buon equilibrio" if pct_ripetizione < 30 else "Molti ingredienti ripetuti: valuta più varietà"),
    })


# sostituti VERI per funzione culinaria (non abbinamenti aromatici)
_SOSTITUTI = {
    "burro": [("margarina","stesso grasso solido"),("olio di cocco","solido, per dolci"),("strutto","grasso animale"),("olio EVO","liquido, meno per dolci")],
    "uova": [("aquafaba (acqua di ceci)","lega e monta come l'albume"),("semi di lino + acqua","lega negli impasti"),("banana schiacciata","lega nei dolci"),("yogurt","umidità e legame")],
    "latte": [("bevanda di soia","simile in proteine"),("bevanda di avena","cremosa, neutra"),("bevanda di mandorla","più leggera"),("latte di cocco","più grasso")],
    "panna": [("latte di cocco","monta se freddo"),("besciamella","per salato"),("anacardi frullati","vegetale cremoso")],
    "zucchero": [("miele","più dolce, liquido"),("sciroppo d'acero","liquido"),("eritritolo","senza calorie"),("zucchero di cocco","indice glicemico più basso")],
    "farina 00": [("farina di riso","senza glutine"),("farina di mandorle","senza glutine, grassa"),("farina integrale","più fibre"),("maizena","per addensare")],
    "lievito di birra": [("lievito madre","più lento, più aroma"),("bicarbonato + acido","lievitazione chimica rapida"),("cremor tartaro + bicarbonato","lievito istantaneo")],
    "vino bianco": [("aceto + brodo","acidità simile"),("succo di limone diluito","acidità"),("brodo","senza alcol")],
    "aceto balsamico": [("aceto di vino + zucchero","agrodolce"),("aceto di mele + miele","agrodolce fruttato")],
}
@bp.route("/v1/menu/sostituzioni/<ingrediente>")
def menu_sostituzioni(ingrediente):
    """Sostituti VERI di un ingrediente (per funzione culinaria), non abbinamenti aromatici."""
    from flask import jsonify
    nl = ingrediente.lower().strip()
    # match diretto o parziale
    for chiave, sostituti in _SOSTITUTI.items():
        if chiave in nl or nl in chiave:
            return jsonify({"ingrediente": ingrediente,
                            "sostituti": [{"ingrediente": s, "perche": p} for s, p in sostituti],
                            "nota": "Sostituti per funzione in cucina. Verifica dosi e resa."})
    return jsonify({"ingrediente": ingrediente, "sostituti": [],
                    "nota": "Nessun sostituto diretto in archivio per questo ingrediente."})


@bp.route("/v1/ingredienti-piu-connessi")
def ingredienti_piu_connessi():
    """Indice degli ingredienti più connessi nel grafo (Cioccolato 281, Limone 214...). Pagina esplorabile."""
    from flask import request, jsonify
    import psycopg2 as _pg
    n = min(int(request.args.get("n", "30")), 60)
    try:
        _c = _pg.connect(DATABASE_URL); _cur = _c.cursor()
        # conto le connessioni abbinamento_aromatico per ogni nodo ingrediente
        _cur.execute("""
            SELECT n.name, COUNT(*) c
            FROM edges e
            JOIN nodes n ON (n.id = e.from_id)
            WHERE e.relation = 'abbinamento_aromatico'
            AND n.type IN ('Ingrediente','Prodotto')
            AND n.name NOT LIKE '%%(%%'
            GROUP BY n.name
            ORDER BY c DESC
            LIMIT %s""", (n,))
        righe = _cur.fetchall()
        _cur.close(); _release_conn(_c)
        classifica = [{"ingrediente": nome, "connessioni": c} for nome, c in righe]
        return jsonify({"classifica": classifica, "totale": len(classifica)})
    except Exception as e:
        return jsonify({"classifica": [], "errore": _testo_errore(e)})


# ── ALIAS ENDPOINT per il frontend (nomi che il frontend si aspetta) ──────────

@bp.route("/v1/sostituti/<ingrediente>")
def sostituti_alias(ingrediente):
    """Alias di /v1/menu/sostituzioni con il contratto che il frontend si aspetta."""
    from flask import jsonify
    nl = ingrediente.lower().strip()
    for chiave, sostituti in _SOSTITUTI.items():
        if chiave in nl or nl in chiave:
            return jsonify({"ingrediente": ingrediente,
                            "sostituti": [{"nome": s, "affinita": 90, "note": p} for s, p in sostituti]})
    return jsonify({"ingrediente": ingrediente, "sostituti": []})


@bp.route("/v1/ingredienti-connessi")
def ingredienti_connessi_alias():
    """Alias di ingredienti-piu-connessi col contratto del frontend."""
    from flask import request, jsonify
    import psycopg2 as _pg
    n = min(int(request.args.get("n", "30")), 60)
    try:
        _c = _pg.connect(DATABASE_URL); _cur = _c.cursor()
        _cur.execute("""SELECT n.name, COUNT(*) c FROM edges e JOIN nodes n ON (n.id = e.from_id)
                        WHERE e.relation = 'abbinamento_aromatico' AND n.type IN ('Ingrediente','Prodotto')
                        AND n.name NOT LIKE '%%(%%' GROUP BY n.name ORDER BY c DESC LIMIT %s""", (n,))
        righe = _cur.fetchall()
        _cur.close(); _release_conn(_c)
        return jsonify({"ingredienti": [{"nome": nome, "n_connessioni": c} for nome, c in righe]})
    except Exception as e:
        return jsonify({"ingredienti": [], "errore": _testo_errore(e)})


@bp.route("/v1/oggi")
def oggi():
    """Il 'percorso del giorno': un fenomeno + un caso diagnostico + un quiz, a rotazione giornaliera."""
    from flask import jsonify
    import psycopg2 as _pg, datetime, hashlib
    oggi_str = datetime.date.today().isoformat()
    seed = int(hashlib.md5(oggi_str.encode()).hexdigest(), 16)
    out = {"data": oggi_str}
    try:
        _c = _pg.connect(DATABASE_URL); _cur = _c.cursor()
        # un fenomeno del giorno
        _cur.execute("SELECT id, name, data FROM nodes WHERE type='Fenomeno' ORDER BY id")
        fen = _cur.fetchall()
        if fen:
            f = fen[seed % len(fen)]
            dd = f[2] if isinstance(f[2], dict) else {}
            out["fenomeno"] = {"id": f[0], "nome": f[1], "target": dd.get("target", "")}
        _cur.close(); _release_conn(_c)
    except Exception:
        pass
    # un caso diagnostico (dal pool casi)
    try:
        out["caso"] = _CASI_POOL[seed % len(_CASI_POOL)]
    except Exception:
        pass
    return jsonify(out)


def _carica_prezzi_cache():
    """{nome_lower: prezzo_kg} dai nodi del grafo in UNA query, per il food cost del planner
    senza 1 query per ingrediente. Fallback ISMEA statico (_PREZZI_FC) resta nel lookup."""
    cache = {}
    try:
        from db import carica_grafo
        _db = carica_grafo()
        import json as _jp
        for r in _db.execute("""SELECT name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                                 AND (data->>'prezzo_kg') IS NOT NULL""").fetchall():
            nm = (r["name"] if hasattr(r, "keys") else r[0] or "").lower().strip()
            dd = r["data"] if hasattr(r, "keys") else r[1]
            dd = dd if isinstance(dd, dict) else (_jp.loads(dd) if dd else {})
            pk = dd.get("prezzo_kg")
            if nm and pk:
                try: cache[nm] = float(pk)
                except Exception: pass
    except Exception:
        pass
    return cache

def _carica_prezzi_utente():
    """Listino prezzi dell'identità corrente: {ingrediente_norm: prezzo_kg}. Una query.
    Nessuna identità (o errore) -> {}: il food cost ripiega su grafo+ISMEA come prima."""
    try:
        # stessa identità del Quaderno (PR quaderno-account): col token il listino è dell'account,
        # e le voci del dispositivo di chi era già collegato passano sull'account
        from routes.quaderno_unico import _chiave as _chiave_quaderno
        tipo_id, chiave = _chiave_quaderno()
    except Exception:
        tipo_id, chiave = (None, None)
    if not tipo_id:
        return {}
    try:
        from routes.listino import carica_prezzi_utente
        grezzo = carica_prezzi_utente(tipo_id, chiave)
        return {k: v["prezzo_kg"] for k, v in grezzo.items()}
    except Exception:
        return {}

def _match_sub(n, tab):
    """Lookup esatto o per sottostringa (il match più lungo vince). Ritorna prezzo o None."""
    if not n or not tab: return None
    if n in tab: return tab[n]
    best = None; bl = 0
    for k, v in tab.items():
        if (k in n or n in k) and len(k) > bl:
            best = v; bl = len(k)
    return best

def _prezzo_kg_src(nome, cache, prezzi_utente=None):
    """Prezzo/kg + FONTE, con precedenza: prezzo TUO (fornitore) > nodo del grafo > ISMEA.
    Ritorna (prezzo|None, fonte) con fonte in {'tuo','grafo','ismea',None}."""
    n = (nome or "").lower().strip()
    if not n: return (None, None)
    if prezzi_utente:
        p = _match_sub(n, prezzi_utente)
        if p is not None: return (p, "tuo")
    p = _match_sub(n, cache)
    if p is not None: return (p, "grafo")
    p = _match_sub(n, _PREZZI_FC)
    if p is not None: return (p, "ismea")
    return (None, None)

def _prezzo_kg_cached(nome, cache, prezzi_utente=None):
    """Compat: solo il prezzo (prima utente, poi grafo, poi ISMEA)."""
    return _prezzo_kg_src(nome, cache, prezzi_utente)[0]

def _food_cost_da_ingredienti(ingr_raw, porzioni, prezzi_cache, prezzi_utente=None):
    """Food cost REALE di un piatto dai suoi ingredienti: grammature × prezzo/kg, diviso per le porzioni.
    Ritorna costo_porzione (dai soli ingredienti con prezzo+quantità), più il conteggio dei mancanti
    per dichiararlo onestamente, e la FONTE prevalente del prezzo. Nessuna query: usa i prezzi
    dell'utente (se passati) + il cache dei nodi + ISMEA statico, in quest'ordine di precedenza."""
    import json as _j
    try:
        ingredienti = ingr_raw if isinstance(ingr_raw, list) else (_j.loads(ingr_raw) if ingr_raw else [])
    except Exception:
        ingredienti = []
    costo_totale = 0.0; validi = 0; mancanti = 0; da_tuoi = 0
    righe = []   # PR food-cost-piatto: il dettaglio per riga, per dichiarare cosa manca (non cambia i conti)
    for i in ingredienti:
        if not isinstance(i, dict): continue
        nome_i = i.get("nome", "")
        qta = i.get("quantita", "") or i.get("quantità", "")
        unita = i.get("unita", "") or i.get("unità", "")
        kg = _parse_qta(qta, unita)
        if isinstance(kg, tuple) and kg and kg[0] == "pz":
            nl = nome_i.lower(); pu = None
            for k, v in _PESO_PEZZO.items():
                if k in nl or nl in k: pu = v; break
            kg = kg[1] * pu if pu else None
        prezzo, fonte = _prezzo_kg_src(nome_i, prezzi_cache, prezzi_utente)
        riga = {"nome": nome_i, "quantita": qta if qta != "" else None, "unita": unita or None,
                "prezzo_kg": prezzo, "fonte": fonte, "costo": None, "mancante": None}
        if isinstance(kg, (int, float)) and prezzo is not None:
            costo_totale += kg * prezzo; validi += 1
            riga["costo"] = round(kg * prezzo, 3)
            if fonte == "tuo": da_tuoi += 1
        elif prezzo is None and nome_i:
            mancanti += 1
            riga["mancante"] = "prezzo"
        else:
            riga["mancante"] = "quantita"
        if nome_i:
            righe.append(riga)
    try:
        porz = int(re.search(r"\d+", str(porzioni)).group()) if porzioni else 4
    except Exception:
        porz = 4
    porz = porz or 4
    # Soglia di onestà: un costo parziale ha senso solo se copre abbastanza ingredienti.
    # Con pochi prezzi (es. 1 su 10) la somma è praticamente falsa (un secondo a 0,02€):
    # meglio dichiarare "insufficiente" che mostrare un numero fuorviante.
    tot = validi + mancanti
    cop = (validi / tot) if tot else 0.0
    cp = round(costo_totale / porz, 2) if (validi >= 2 and cop >= 0.5) else None
    # fonte prevalente del piatto: 'tuo' se tutti i validi sono prezzi tuoi, 'misto' se alcuni,
    # 'riferimento' se nessuno (grafo/ISMEA). Serve a dichiarare onestamente da dove viene il numero.
    if cp is None or validi == 0:
        fonte_piatto = None
    elif da_tuoi == validi:
        fonte_piatto = "tuo"
    elif da_tuoi > 0:
        fonte_piatto = "misto"
    else:
        fonte_piatto = "riferimento"
    return {"costo_porzione": cp, "validi": validi, "mancanti": mancanti,
            "copertura": round(cop, 2), "da_tuoi": da_tuoi, "fonte_piatto": fonte_piatto,
            "righe": righe, "costo_righe_con_prezzo": round(costo_totale / porz, 2) if validi else None}

def _food_cost_planner(fc):
    """Campi food cost di un piatto del Planner, dal risultato di _food_cost_da_ingredienti.
    Giro 23/12 (difetto A): circa 14 piatti su 90 mostravano solo «n.d.». Ora, come nel calcolatore
    (#842), il piatto senza costo dice PERCHÉ: food_cost_motivo in
      'prezzo_mancante' | 'dose_mancante' | 'dose_e_prezzo_mancanti' | 'troppo_pochi_dati' | 'senza_ingredienti'
    con i nomi delle righe senza prezzo / senza dose e, se qualche riga ha prezzo e dose, il totale
    PARZIALE delle sole righe con prezzo (dichiarato come tale: non è il costo del piatto).
    Un costo calcolato con righe senza dose ora è anche lui «parziale» (prima lo era solo per i
    prezzi mancanti: le dosi mancanti sparivano dal conto senza asterisco)."""
    righe = fc.get("righe") or []
    senza_prezzo = [r["nome"] for r in righe if r.get("mancante") == "prezzo"]
    senza_dose = [r["nome"] for r in righe if r.get("mancante") == "quantita"]
    out = {}
    if fc.get("costo_porzione") is not None:
        out["food_cost_teorico"] = fc["costo_porzione"]
        out["food_cost_fonte"] = fc["fonte_piatto"]  # 'tuo' | 'misto' | 'riferimento'
        if senza_prezzo or senza_dose:
            out["food_cost_parziale"] = True
            out["food_cost_mancanti"] = len(senza_prezzo) + len(senza_dose)
            out["food_cost_senza_prezzo"] = senza_prezzo[:8]
            out["food_cost_senza_dose"] = senza_dose[:8]
        return out
    out["food_cost_teorico"] = None
    # Quale mancanza BLOCCA il calcolo (soglia di _food_cost_da_ingredienti: almeno 2 righe con
    # prezzo e dose, e almeno metà delle righe con prezzo). Le righe senza dose non entrano nella
    # copertura: pesano solo quando le righe valide sono meno di 2. Così «sale q.b.» non fa dire
    # «dose mancante» a un piatto fermo per il prezzo dei carciofi.
    dose_blocca = bool(senza_dose) and (fc.get("validi") or 0) < 2
    if not righe:
        motivo, nota = "senza_ingredienti", "ingredienti senza nome: nessun calcolo possibile"
    elif senza_prezzo and dose_blocca:
        motivo, nota = "dose_e_prezzo_mancanti", "mancano dosi e prezzi di alcuni ingredienti"
    elif senza_prezzo:
        motivo, nota = "prezzo_mancante", "manca il prezzo di alcuni ingredienti"
    elif dose_blocca:
        motivo, nota = "dose_mancante", "manca la dose di alcuni ingredienti"
    else:
        motivo, nota = "troppo_pochi_dati", "troppo pochi ingredienti con prezzo e dose per una stima"
    out["food_cost_motivo"] = motivo
    out["food_cost_nota"] = nota
    out["food_cost_senza_prezzo"] = senza_prezzo[:8]
    out["food_cost_senza_dose"] = senza_dose[:8]
    out["food_cost_righe"] = len(righe)
    out["food_cost_righe_con_costo"] = fc.get("validi") or 0
    if fc.get("validi") and (fc.get("costo_righe_con_prezzo") or 0) > 0:
        out["food_cost_totale_parziale"] = fc.get("costo_righe_con_prezzo")
    return out


@bp.route("/v1/menu/food-cost", methods=["POST"])
def menu_food_cost():
    """Food cost delle voci di un menu, riusando il motore a 3 stati del Planner
    (prezzo TUO > grafo > ISMEA) con la soglia di onestà (>=50% copertura, >=2 validi).
    Ogni voce porta i suoi ingredienti con grammature; dove mancano quantità o prezzi,
    si DICHIARA, non si approssima (precisazione revisore sul food cost).
    PR food-cost-piatto: se una voce non ha dosi negli ingredienti ma le ha SCRITTE nella
    descrizione («spaghetti 100 g, pomodoro 150 g»), si leggono da lì (food_cost_testo, senza AI).
    Ogni voce porta le sue righe (prezzo mancante / quantità mancante per riga) e, se il costo non
    passa la soglia, il totale PARZIALE delle sole righe con prezzo, dichiarato come tale."""
    from flask import request, jsonify
    from food_cost_testo import grammature_da_testo, ha_grammature
    body = request.get_json(silent=True) or {}
    voci = body.get("voci", []) or []
    if not isinstance(voci, list):
        voci = []
    prezzi_cache = _carica_prezzi_cache()
    prezzi_utente = _carica_prezzi_utente()
    out = []; totale = 0.0; n_cost = 0; usa_tuoi = False
    for v in voci[:200]:
        if not isinstance(v, dict):
            continue
        nome = (v.get("nome") or "").strip() or "—"
        ingr = v.get("ingredienti") or []
        norm = []
        for i in ingr if isinstance(ingr, list) else []:
            if isinstance(i, str):
                norm.append({"nome": i})
            elif isinstance(i, dict):
                norm.append(i)
        da_descrizione = False
        desc = v.get("descrizione")
        if not ha_grammature(norm) and isinstance(desc, str) and desc.strip():
            lette = grammature_da_testo(desc)
            if ha_grammature(lette):
                norm = lette; da_descrizione = True
        fc = _food_cost_da_ingredienti(norm, 1, prezzi_cache, prezzi_utente)
        cp = fc.get("costo_porzione")
        righe = fc.get("righe") or []
        n_ok = sum(1 for r in righe if r.get("costo") is not None)
        if cp is not None:
            totale += cp; n_cost += 1
            if fc.get("fonte_piatto") in ("tuo", "misto"):
                usa_tuoi = True
            stato = "calcolato"
        else:
            stato = "senza_grammature" if not ha_grammature(norm) else "prezzi_insufficienti"
        voce = {"nome": nome, "costo": cp, "stato": stato,
                "fonte": fc.get("fonte_piatto"), "copertura": fc.get("copertura"),
                "validi": fc.get("validi"), "mancanti": fc.get("mancanti"),
                "righe": righe, "righe_con_costo": n_ok, "righe_totali": len(righe),
                "parziale": n_ok < len(righe),
                "grammature_da_descrizione": da_descrizione}
        if cp is None and n_ok:
            voce["costo_parziale"] = fc.get("costo_righe_con_prezzo")
        out.append(voce)
    return jsonify({
        "voci": out,
        "totale_calcolato": round(totale, 2) if n_cost else None,
        "n_calcolate": n_cost, "n_voci": len(out),
        "fonte": ("prezzi tuoi dove disponibili, poi grafo/ISMEA" if usa_tuoi
                  else "prezzi di riferimento (grafo/ISMEA orientativi)"),
        "nota": "Food cost reale dove ci sono grammature e prezzi; dove mancano, è dichiarato, mai approssimato."
    })


@bp.route("/v1/planner/genera", methods=["POST"])
def planner_genera():
    """Motore Planner: genera un calendario menu. Matematica pura (no AI): pesca piatti per portata,
    filtra stagione, non ripete entro X giorni, bilancia. Genera il Planner Object."""
    from flask import request, jsonify
    import psycopg2 as _pg, datetime, random
    d = request.get_json(force=True) or {}
    giorni = min(int(d.get("giorni", 30)), 60)
    slot = d.get("slot", ["primo", "secondo", "contorno"])  # portate per giorno
    no_ripeti_giorni = int(d.get("no_ripeti_giorni", 5))
    mese = int(d.get("mese", datetime.date.today().month))
    lock = d.get("lock", {})  # {"giorno_index": {"portata": "ricetta_id"}} piatti fissi
    target_fc = d.get("target_food_cost_giorno")  # €/giorno max, opzionale
    escludi_ing = [str(x).lower().strip() for x in (d.get("escludi_ingredienti") or []) if str(x).strip()]
    # esclusioni (collaudo 22/12, P-2): le parole che nominano un allergene UE passano dal motore
    # allergeni (ingredienti + nome); le altre restano confronto di testo.
    # Tre stati (revisore 23/12): allergene certo -> fuori; non verificato -> resta segnato (fuori
    # solo con la modalità rigorosa, scelta dall'utente, spenta di default); il resto entra.
    from routes.planner_esclusioni import prepara as _esc_prepara, valuta as _esc_valuta, \
        nomi_allergeni as _esc_nomi, AVVERTENZA as _esc_avvertenza
    esc_allergeni, esc_testo = _esc_prepara(escludi_ing)
    rigorosa = d.get("modalita_rigorosa") in (True, 1, "1", "true", "on")
    esclusi_conta = {"allergene": 0, "testo": 0, "nv_possibile": 0, "nv_dati": 0, "valutati": 0}
    lock_scartati = 0
    # mese -> stagione
    STAG = {12: "inverno", 1: "inverno", 2: "inverno", 3: "primavera", 4: "primavera", 5: "primavera",
            6: "estate", 7: "estate", 8: "estate", 9: "autunno", 10: "autunno", 11: "autunno"}
    stagione = STAG.get(mese, "")
    try:
        # helper stagione: riuso la logica di stagione.py (niente calendario duplicato)
        _stag_fn = None
        try:
            from stagione import _stagione_ingrediente as _stag_fn
        except Exception:
            try:
                from routes.stagione import _stagione_ingrediente as _stag_fn
            except Exception:
                _stag_fn = None
        def _nomi_ingredienti(ingr_raw):
            try:
                import json as _j
                lst = ingr_raw if isinstance(ingr_raw, list) else (_j.loads(ingr_raw) if ingr_raw else [])
                return [(i.get("nome", "") if isinstance(i, dict) else str(i)) for i in lst]
            except Exception:
                return []
        _c = _pg.connect(DATABASE_URL); _cur = _c.cursor()
        # per ogni portata: piatti disponibili, con ESCLUSIONI (filtro netto) e STAGIONE (flag per preferenza)
        # PORTATA (giro 23/12, difetto A): la colonna ricette.portata ha errori di dato (Zuppa Inglese
        # e Baklava tra i primi, salse tra i contorni). Si legge com'è e si passa da una regola
        # esplicita (portate_planner.py): dolci -> dolce, salse/fondi/basi -> "base", che non è una
        # portata del menu. Il database non si tocca: gli ID stanno nell'elenco per un lotto futuro.
        from portate_planner import portata_effettiva as _portata_eff
        _slot_set = set(slot)
        piatti_per_portata = {p: [] for p in _slot_set}
        portate_spostate = []   # [{"nome", "da", "a", "motivo"}]
        for portata in _slot_set:
            _cur.execute("""SELECT id, nome, ingredienti, porzioni, disciplina FROM ricette WHERE portata = %s
                            AND (ingredienti IS NOT NULL AND ingredienti::text NOT IN ('[]','null',''))
                            ORDER BY random() LIMIT 200""", (portata,))
            for r in _cur.fetchall():
                _eff, _motivo_p = _portata_eff(r[1], portata, r[4] if len(r) > 4 else None)
                if _motivo_p:
                    portate_spostate.append({"nome": r[1], "da": portata, "a": _eff, "motivo": _motivo_p})
                if _eff not in _slot_set:
                    continue   # una base (o un dolce senza la portata «dolce» scelta) non entra nel menu
                lista = piatti_per_portata[_eff]
                nomi = _nomi_ingredienti(r[2])
                # esclusioni: allergeni col motore dell'app (tre stati), il resto per testo
                _verifica = None
                if esc_allergeni or esc_testo:
                    esclusi_conta["valutati"] += 1
                    _stato, _verifica = _esc_valuta(r[1], nomi, esc_allergeni, esc_testo)
                    if _stato in ("allergene", "testo"):
                        esclusi_conta[_stato] += 1
                        continue
                    if _stato == "non_verificata":
                        esclusi_conta["nv_possibile" if _verifica["causa"] == "possibile" else "nv_dati"] += 1
                        if rigorosa:
                            continue
                # fuori stagione: contiene un ingrediente mappato e NON di stagione nel mese scelto
                fuori = False
                if _stag_fn:
                    for n in nomi:
                        try:
                            ds, _ = _stag_fn(n, mese)
                            if ds is False:
                                fuori = True; break
                        except Exception:
                            pass
                lista.append({"id": r[0], "nome": r[1], "fuori_stagione": fuori,
                              "_ingr": r[2], "_porz": r[3], "_verifica": _verifica})
        # piatti fissi (lock): con un'esclusione attiva passano lo stesso controllo; se non lo
        # superano il fisso viene ignorato e lo slot si sceglie come gli altri. Un fisso non
        # verificato resta (segnato), tranne in modalità rigorosa.
        lock_vietati, lock_verifica = set(), {}
        _lock_ids = sorted({str(v) for lg in (lock or {}).values() if isinstance(lg, dict) for v in lg.values()})
        if _lock_ids and (esc_allergeni or esc_testo):
            _cur.execute("SELECT id, nome, ingredienti FROM ricette WHERE id::text = ANY(%s)", (_lock_ids,))
            _trovati = set()
            for r in _cur.fetchall():
                _trovati.add(str(r[0]))
                _st, _ver = _esc_valuta(r[1], _nomi_ingredienti(r[2]), esc_allergeni, esc_testo)
                if _st in ("allergene", "testo") or (_st == "non_verificata" and rigorosa):
                    lock_vietati.add(str(r[0]))
                elif _st == "non_verificata":
                    lock_verifica[str(r[0])] = _ver
            lock_vietati |= set(_lock_ids) - _trovati      # ricetta sconosciuta: non verificabile, fuori
        _cur.close(); _release_conn(_c)
        prezzi_cache = _carica_prezzi_cache()  # una query sola, poi lookup in-memory per ogni piatto
        prezzi_utente = _carica_prezzi_utente()  # listino del fornitore dell'utente: ha precedenza
        # genero il calendario con rotazione (no-ripeti)
        oggi = datetime.date.today()
        usati_recenti = {}  # ricetta_id -> ultimo giorno usato
        calendario = []
        for g in range(1, giorni + 1):
            data_g = (oggi + datetime.timedelta(days=g - 1)).isoformat()
            slot_piatti = []
            for idx, portata in enumerate(slot):
                # lock pin?
                lg = lock.get(str(g), {})
                if portata in lg and str(lg[portata]) in lock_vietati:
                    lock_scartati += 1
                elif portata in lg:
                    _sp_lock = {"slot_index": idx + 1, "portata": portata,
                                "ricetta_id": lg[portata], "locked": True}
                    if str(lg[portata]) in lock_verifica:
                        _sp_lock["allergeni_stato"] = "non_verificata"
                        _sp_lock["allergeni_verifica"] = lock_verifica[str(lg[portata])]
                    slot_piatti.append(_sp_lock)
                    continue
                # pesca un piatto non usato di recente
                _pool = piatti_per_portata.get(portata, [])
                candidati = [p for p in _pool
                             if usati_recenti.get(p["id"], -99) < g - no_ripeti_giorni]
                if not candidati:
                    candidati = _pool
                # preferisci i piatti di stagione, ma non bloccare il menu se non ce ne sono
                _in_stag = [p for p in candidati if not p.get("fuori_stagione")]
                if _in_stag:
                    candidati = _in_stag
                if candidati:
                    scelto = random.choice(candidati)
                    usati_recenti[scelto["id"]] = g
                    sp = {"slot_index": idx + 1, "portata": portata,
                          "ricetta_id": scelto["id"], "nome": scelto["nome"]}
                    if scelto.get("_verifica"):
                        # non verificato per gli allergeni esclusi: resta, ma si vede (e perché)
                        sp["allergeni_stato"] = "non_verificata"
                        sp["allergeni_verifica"] = scelto["_verifica"]
                    # food cost REALE del piatto (grammature × prezzi, in-memory)
                    fc = _food_cost_da_ingredienti(scelto.get("_ingr"), scelto.get("_porz"), prezzi_cache, prezzi_utente)
                    sp.update(_food_cost_planner(fc))
                    slot_piatti.append(sp)
            calendario.append({"giorno_index": g, "data_target": data_g, "is_locked": str(g) in lock,
                               "slot_piatti": slot_piatti})
        # food cost REALE per giorno: somma dei piatti con prezzo; i piatti senza prezzo sono
        # dichiarati (non riempiti con un fisso). Il food_cost_teorico per piatto è già stato
        # calcolato dagli ingredienti al momento della scelta.
        for gg in calendario:
            costi_g = [sp["food_cost_teorico"] for sp in gg["slot_piatti"] if sp.get("food_cost_teorico") is not None]
            gg["food_cost_giorno"] = round(sum(costi_g), 2) if costi_g else None
            gg["food_cost_giorno_parziale"] = any(
                sp.get("food_cost_parziale") or sp.get("food_cost_teorico") is None for sp in gg["slot_piatti"])
            if target_fc and gg["food_cost_giorno"] is not None:
                gg["sfora_budget"] = gg["food_cost_giorno"] > float(target_fc)
        # analisi
        tutti_piatti = [sp for gg in calendario for sp in gg["slot_piatti"]]
        costi = [sp["food_cost_teorico"] for sp in tutti_piatti if sp.get("food_cost_teorico") is not None]
        piatti_con_costo = len(costi)
        piatti_senza = len(tutti_piatti) - piatti_con_costo
        piatti_parziali = sum(1 for sp in tutti_piatti if sp.get("food_cost_parziale"))
        piatti_prezzo_tuo = sum(1 for sp in tutti_piatti if sp.get("food_cost_fonte") in ("tuo", "misto"))
        # perché manca il food cost (giro 23/12): conteggio per motivo, come nel calcolatore (#842)
        senza_per_motivo = {}
        for sp in tutti_piatti:
            if sp.get("food_cost_teorico") is None and sp.get("food_cost_motivo"):
                senza_per_motivo[sp["food_cost_motivo"]] = senza_per_motivo.get(sp["food_cost_motivo"], 0) + 1
        fc_totale = round(sum(costi), 2) if costi else 0.0
        fc_medio_giorno = round(fc_totale / max(giorni, 1), 2) if costi else None
        # fonte dichiarata, onesta: cambia se l'utente ha un listino proprio
        if prezzi_utente and piatti_prezzo_tuo:
            fonte_txt = ("in parte dal tuo listino (%d piatti su %d), il resto da nodi del grafo + "
                         "ISMEA 2024-2025 (orientativi)") % (piatti_prezzo_tuo, piatti_con_costo)
        else:
            fonte_txt = "prezzi dai nodi del grafo + ISMEA 2024-2025 (orientativi), non del tuo fornitore"
        _nv = esclusi_conta["nv_possibile"] + esclusi_conta["nv_dati"]
        return jsonify({
            "planner_id": f"plan_{oggi.isoformat()}_{random.randint(100,999)}",
            "meta_config": {"durata_giorni": giorni, "slot": slot, "stagione": stagione,
                            "no_ripeti_giorni": no_ripeti_giorni,
                            "stagione_applicata": bool(_stag_fn), "esclusi_ingredienti": escludi_ing,
                            "esclusione_allergeni": {
                                "allergeni": _esc_nomi(esc_allergeni),
                                "modalita_rigorosa": rigorosa,
                                "piatti_valutati": esclusi_conta["valutati"],
                                "esclusi_allergene_certo": esclusi_conta["allergene"],
                                "non_verificati": _nv,
                                "non_verificati_per_possibile_presenza": esclusi_conta["nv_possibile"],
                                "non_verificati_per_dati_insufficienti": esclusi_conta["nv_dati"],
                                "non_verificati_esclusi": _nv if rigorosa else 0,
                                "piatti_esclusi": esclusi_conta["allergene"] + (_nv if rigorosa else 0),
                                "fissi_ignorati": lock_scartati,
                                "regola": ("fuori i piatti con l'allergene certo; i non verificati (allergene "
                                           "possibile o dati insufficienti) " +
                                           ("fuori anche loro: modalità rigorosa" if rigorosa else
                                            "restano, segnati «non verificato»")),
                                "avvertenza": _esc_avvertenza},
                            "piatti_esclusi_per_testo": esclusi_conta["testo"],
                            "portate_corrette": {
                                "spostati": len(portate_spostate),
                                "fuori_dal_menu": sum(1 for x in portate_spostate if x["a"] not in _slot_set),
                                "regola": ("dolci (pasticceria/gelateria o nome di un dolce) -> dolce; salse, "
                                           "fondi, brodi e basi di pasticceria -> basi, fuori dal menu; "
                                           "il database non viene modificato"),
                                "esempi": portate_spostate[:12]}},
            "calendario": calendario,
            "analisi": {"n_piatti_totali": len(tutti_piatti),
                        "piatti_unici": len(set(sp.get("ricetta_id") for sp in tutti_piatti)),
                        "food_cost_medio_giorno_eur": fc_medio_giorno,
                        "food_cost_totale_periodo_eur": fc_totale,
                        "food_cost_piatti_con_prezzo": piatti_con_costo,
                        "food_cost_piatti_senza_prezzo": piatti_senza,
                        "food_cost_piatti_parziali": piatti_parziali,
                        "food_cost_piatti_prezzo_tuo": piatti_prezzo_tuo,
                        "food_cost_senza_per_motivo": senza_per_motivo,
                        "food_cost_fonte": fonte_txt}
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})


@bp.route("/v1/ricetta/<ricetta_id>/sicurezza")
def ricetta_sicurezza(ricetta_id):
    """Profilo di sicurezza di una ricetta del ricettario — CONTENUTO (revisore, 19/12 notte).
    Prima assegnava pH, Aw, durata e rischio in base a PAROLE NEL NOME (es. «pizza in teglia»
    → 10 giorni a temperatura ambiente, rischio basso; «sott'olio» → 180 giorni a 20 °C).
    Ora non valuta nulla e non legge il database: risponde sempre «non valutabile».
    I campi del contratto restano presenti ma null; flag_rischio = "non_valutabile"
    (null prima significava «nessun avviso»). Stato 200 per non rompere i client."""
    from flask import jsonify
    from cifra_utils import (SICUREZZA_MOTIVO, SICUREZZA_AVVERTENZA, SICUREZZA_DISCLAIMER,
                             SICUREZZA_FLAG_NON_VALUTABILE)
    return jsonify({
        "ricetta_id": ricetta_id,
        "valutabile": False,
        "motivo": SICUREZZA_MOTIVO,
        "avvertenza": SICUREZZA_AVVERTENZA,
        "ph_stimato": None,
        "aw_stimata": None,
        "temperatura_conservazione_max_c": None,
        "shelf_life_giorni": None,
        "metodo_conservazione": None,
        "zona_pericolo": None,
        "flag_rischio": SICUREZZA_FLAG_NON_VALUTABILE,
        "note_sicurezza": "Non valutabile: Matter non stima la sicurezza di una ricetta dal suo nome.",
        "disclaimer": SICUREZZA_DISCLAIMER,
    })


# ═══ SCORE DI SENSO CULINARIO (Board 65F #452: i composti sono una prova, non un permesso) ═══
# Combina 4 segnali invece del solo overlap molecolare. Sotto soglia, un abbinamento NON appare.
# NOTA: lo score molecolare (_score_senso + _CAT_COMPATIBILI) e' stato rimosso.
# Dava "slop" e il suo risultato (suggeriti_analogia) era gia disattivato in output:
# si calcolava ~626 query per scartarle. Il Composer suggerisce per TRADIZIONE e CONTRASTO.

@bp.route("/v1/composer/prossimi", methods=["POST"])
def composer_prossimi():
    """CUORE DEL COMPOSER: dato un insieme di ingredienti gia scelti, calcola il profilo sensoriale
    cumulato e restituisce i prossimi ingredienti compatibili per ANALOGIA (composti condivisi) e
    CONTRASTO (proprieta che bilanciano). Motore a catena: ogni scelta ricalcola le proposte."""
    from flask import request, jsonify
    import psycopg2 as _pg, json as _j
    d = request.get_json(force=True) or {}
    scelti = d.get("ingredienti", [])  # lista di nomi o id gia in ricetta
    if not scelti:
        return jsonify({"errore": "servono ingredienti di partenza"}), 400
    P = ["dolce","salato","acido","amaro","umami","grasso","corposita","croccante","astringente","piccante","termico","aroma_fresco","aroma_caldo","effervescenza","fermentato","alcolico"]
    try:
        _c = _pg.connect(DATABASE_URL); _cur = _c.cursor()
        # 1. risolvo gli ingredienti scelti (id + proprieta + composti)
        # MODELLO (deciso dal revisore): NON media. DOMINANTE + MODIFICATORI: ogni dimensione del PROFILO
        # POTENZIALE e' il MASSIMO tra gli ingredienti (il picco resta visibile - un piatto con limone E' acido,
        # non "mediamente acido"). Gli ingredienti SENZA profilo NON contano come zero: vengono SEGNALATI.
        ids_scelti = []
        profilo = {k: 0.0 for k in P}
        senza_profilo = []   # ingredienti di cui non sappiamo il profilo (li segnaliamo, non li trattiamo come neutri)
        contributi = {k: [] for k in P}  # per ogni dimensione, chi contribuisce (per "cosa introduce")
        for s in scelti:
            _cur.execute("""SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                            AND (LOWER(name)=LOWER(%s) OR id=%s) ORDER BY (id LIKE 'ing-%%') DESC LIMIT 1""", (s, s))
            r = _cur.fetchone()
            if not r:
                senza_profilo.append(s); continue
            nid, nome_ing, data = r
            ids_scelti.append(nid)
            dd = data if isinstance(data, dict) else (_j.loads(data) if data else {})
            prop = dd.get("proprieta") or {}
            prop_valida = {k: float(prop.get(k, 0)) for k in P if prop.get(k)}
            if not prop_valida:
                # ingrediente senza profilo: NON e' zero, e' SCONOSCIUTO -> segnalo
                senza_profilo.append(nome_ing)
            else:
                # DOMINANTE+MODIFICATORI: ogni dimensione = il MASSIMO (il picco non si spegne)
                for k, v in prop_valida.items():
                    if abs(v) > abs(profilo[k]):
                        profilo[k] = v
                    if v != 0:
                        contributi[k].append(nome_ing)
        for k in P: profilo[k] = round(profilo[k], 1)

        # 2. determino i CONTRASTI necessari (clausole sensoriali)
        contrasti_richiesti = []
        if profilo["grasso"] >= 6 and profilo["acido"] < 4:
            contrasti_richiesti.append(("acido", "Il piatto e' grasso: serve acidita' che taglia (grasso_taglia_acido)"))
        if profilo["piccante"] >= 6 and profilo["dolce"] < 3:
            contrasti_richiesti.append(("dolce", "Il piatto e' piccante: un tocco dolce bilancia (piccante_bilancia_dolce)"))
        if profilo["dolce"] >= 7 and profilo["amaro"] < 2 and profilo["acido"] < 3:
            contrasti_richiesti.append(("amaro", "Il piatto e' molto dolce: amaro o acido danno equilibrio"))
        if profilo["umami"] >= 7 and profilo["acido"] < 3:
            contrasti_richiesti.append(("acido", "Umami intenso: acidita' lo rende piu' vivo"))

        # categorie/tipi degli ingredienti gia scelti (per escludere i parenti: no manzo->tagli di manzo)
        cat_scelte = set(); tipi_scelti = set()
        for _ids in ids_scelti:
            _cur.execute("SELECT data FROM nodes WHERE id=%s", (_ids,))
            _rs = _cur.fetchone()
            if _rs:
                _dds = _rs[0] if isinstance(_rs[0], dict) else _j.loads(_rs[0])
                if _dds.get('categoria'): cat_scelte.add(str(_dds['categoria']).lower())
                if _dds.get('tipo_base'): tipi_scelti.add(str(_dds['tipo_base']).lower())
        # 3. candidati: ingredienti NON gia scelti, con proprieta o composti
        _cur.execute("""SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                        AND (data ? 'proprieta') AND name NOT LIKE '%%(%%' LIMIT 313""")
        contrasto = []
        for nid, nome, data in _cur.fetchall():
            if nid in ids_scelti: continue
            dd = data if isinstance(data, dict) else _j.loads(data)
            # NO PARENTI: se stessa categoria o stesso tipo_base di un ingrediente gia scelto, salto
            _catc = str(dd.get('categoria','')).lower(); _tipc = str(dd.get('tipo_base','')).lower()
            if (_catc and _catc in cat_scelte) or (_tipc and _tipc in tipi_scelti): continue
            prop = dd.get("proprieta", {})
            # scarto id grezzi e nodi nascosti all'utente (FASE A pulizia)
            if dd.get('nascosto_utente'): continue
            if '_' in nome or any(x in nome.lower() for x in ['_tea','_beer','_oil','beer','oleoresin']):
                continue
            if nome.count(',') >= 2: continue  # nomi USDA lunghi
            # CONTRASTO: soddisfa una clausola richiesta? MA deve essere culinariamente compatibile
            motivo_contrasto = None
            _cc = (dd.get('categoria','') or '').lower()
            # scarto acidi/contrasti da bar/cocktail per ingredienti di cucina (shrub, aceti da bere...)
            _nome_l = nome.lower()
            _incompat = any(x in _nome_l for x in ['shrub','da bere','al lampone','aromatizzato','cordiale','bitter','tonica','soda'])
            # compatibilita categoria: se scelte sono cucina e candidato e' bar, salto (e viceversa)
            _cat_ok = True
            if _cc and cat_scelte:
                _bar_cats = {'bar','cocktail','distillato','liquore'}
                scelte_bar = bool(cat_scelte & _bar_cats)
                cand_bar = _cc in _bar_cats
                if scelte_bar != cand_bar: _cat_ok = False  # contesti diversi
            if not _incompat and _cat_ok:
                for prop_needed, spieg in contrasti_richiesti:
                    if prop.get(prop_needed, 0) >= 6:
                        motivo_contrasto = spieg; break
            if motivo_contrasto:
                contrasto.append({"id": nid, "nome": nome, "motivo": motivo_contrasto,
                                  "valore": prop.get(prop_needed, 0)})
        # TRADIZIONE (fiducia alta): abbinamenti documentati degli ingredienti scelti
        tradizione = []
        if ids_scelti:
            _cur.execute("""SELECT DISTINCT n.name, e.data FROM edges e JOIN nodes n ON n.id=e.to_id
                            WHERE e.from_id = ANY(%s) AND e.relation='abbinamento_tradizionale'
                            AND COALESCE((n.data->>'nascosto_utente'),'false') <> 'true' LIMIT 8""", (ids_scelti,))
            for _nm, _ed in _cur.fetchall():
                _ad = _ed if isinstance(_ed, dict) else (_j.loads(_ed) if _ed else {})
                tradizione.append({"nome": _nm, "piatto": _ad.get("piatto",""), "fiducia": "alta"})
        _cur.close(); _release_conn(_c)
        # dimensioni DOMINANTI (>=6) vs SECONDARIE (3-5) - per la UI "cosa caratterizza"
        prof_pieno = {k: v for k, v in profilo.items() if v != 0}
        dominanti = {k: v for k, v in prof_pieno.items() if abs(v) >= 6}
        # cosa_introduce: per ogni dimensione presente, QUALI ingredienti la portano (profilo vivo)
        cosa_introduce = {k: contributi[k] for k in prof_pieno if contributi.get(k)}
        return jsonify({
            "ingredienti_in_ricetta": scelti,
            "profilo_potenziale": prof_pieno,  # il nome corretto: e' POTENZIALE, non previsione del piatto
            "profilo_sensoriale": prof_pieno,  # compat: stesso dato
            "dimensioni_dominanti": dominanti,
            "senza_profilo": senza_profilo,    # ingredienti di cui NON sappiamo il profilo (NON sono neutri)
            "nota_profilo": ("profilo POTENZIALE dai singoli ingredienti (il picco piu alto per dimensione), "
                             "non una previsione del gusto del piatto - quello dipende da dosi, matrice e preparazione"
                             + (f". Attenzione: {', '.join(senza_profilo)} senza profilo noto, non inclusi" if senza_profilo else "")),
            "contrasti_da_bilanciare": [{"proprieta": p, "spiegazione": s} for p, s in contrasti_richiesti],
            "cosa_introduce": cosa_introduce,  # profilo vivo: chi porta ogni dimensione
            "suggeriti_tradizione": tradizione,
            "suggeriti_analogia": [],  # il molecolare non SUGGERISCE piu (dava slop). Resta come spiegazione.
            "suggeriti_contrasto": contrasto[:6],
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})


@bp.route("/v1/composer/obiettivo", methods=["POST"])
def composer_obiettivo():
    """Il Composer parte da un OBIETTIVO sensoriale (es. umami avvolgente, freschezza agrumata)
    e pesca l'ingrediente-fulcro coerente + i primi compatibili. Poi si continua con /prossimi."""
    from flask import request, jsonify
    import psycopg2 as _pg, json as _j
    d = request.get_json(force=True) or {}
    obiettivo = (d.get("obiettivo") or "").lower().strip()
    # mappa obiettivo -> proprieta target dominante
    OBIETTIVI = {
        "umami": ("umami", "Sapore pieno e avvolgente, quinto gusto"),
        "umami avvolgente": ("umami", "Sapore pieno e avvolgente"),
        "freschezza": ("aroma_fresco", "Note fresche, agrumate, erbacee"),
        "freschezza agrumata": ("acido", "Acidita' e freschezza agrumata"),
        "dolcezza": ("dolce", "Dolce equilibrato"),
        "comfort": ("grasso", "Avvolgente, rotondo, confortante"),
        "comfort avvolgente": ("grasso", "Avvolgente e rotondo"),
        "sapidita": ("salato", "Sapido, deciso"),
        "amaro": ("amaro", "Amaro elegante, tostato"),
        "piccante": ("piccante", "Calore, spinta piccante"),
        "affumicato": ("aroma_caldo", "Note affumicate, tostate"),
        "acidita": ("acido", "Acidita' viva"),
        "acido": ("acido", "Acidita' viva, agrumata"),
        "croccantezza": ("croccante", "Struttura croccante"),
        "croccante": ("croccante", "Struttura croccante"),
        "salato": ("salato", "Sapido, deciso"),
        "grasso": ("grasso", "Avvolgente, rotondo"),
        "alcolico": ("alcolico", "Struttura e spinta del distillato"),
        "strutturato": ("alcolico", "Corpo alcolico, struttura da distillato"),
    }
    prop_target, descr = OBIETTIVI.get(obiettivo, (None, None))
    if not prop_target:
        # match parziale
        for k, v in OBIETTIVI.items():
            if k in obiettivo or obiettivo in k:
                prop_target, descr = v; break
    if not prop_target:
        return jsonify({"errore": "obiettivo non riconosciuto",
                        "obiettivi_validi": list(set(v[0] for v in OBIETTIVI.values()))}), 400
    try:
        _c = _pg.connect(DATABASE_URL); _cur = _c.cursor()
        # ingredienti-fulcro: quelli col valore piu alto nella proprieta target
        _cur.execute("""SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                        AND (data ? 'proprieta') AND name NOT LIKE '%%(%%'""")
        candidati = []
        for nid, nome, data in _cur.fetchall():
            dd = data if isinstance(data, dict) else _j.loads(data)
            if dd.get('nascosto_utente'): continue
            if '_' in nome or nome.count(',') >= 2: continue  # nomi grezzi/USDA
            v = dd.get("proprieta", {}).get(prop_target, 0)
            if v >= 6:
                candidati.append({"id": nid, "nome": nome, "intensita": v})
        candidati.sort(key=lambda x: -x["intensita"])
        _cur.close(); _release_conn(_c)
        return jsonify({
            "obiettivo": obiettivo,
            "proprieta_target": prop_target,
            "descrizione": descr,
            "ingredienti_fulcro": candidati[:8],
            "nota": "Scegli un ingrediente-fulcro, poi usa /v1/composer/prossimi per costruire a catena."
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})


@bp.route("/v1/composer/diagnosi", methods=["POST"])
def composer_diagnosi():
    """DIAGNOSI finale della ricetta creata col Composer: profilo sensoriale, equilibrio, fenomeni
    coinvolti, squilibri residui. La scheda che chiude la creazione."""
    from flask import request, jsonify
    import psycopg2 as _pg, json as _j
    d = request.get_json(force=True) or {}
    scelti = d.get("ingredienti", [])
    if not scelti:
        return jsonify({"errore": "servono ingredienti"}), 400
    P = ["dolce","salato","acido","amaro","umami","grasso","corposita","croccante","astringente","piccante","termico","aroma_fresco","aroma_caldo","effervescenza","fermentato","alcolico"]
    try:
        _c = _pg.connect(DATABASE_URL); _cur = _c.cursor()
        profilo = {k: 0.0 for k in P}; n = 0; fenomeni = set()
        for s in scelti:
            _cur.execute("""SELECT id, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                            AND (LOWER(name)=LOWER(%s) OR id=%s) LIMIT 1""", (s, s))
            r = _cur.fetchone()
            if not r: continue
            nid, data = r
            dd = data if isinstance(data, dict) else (_j.loads(data) if data else {})
            prop = dd.get("proprieta")
            if prop:
                n += 1
                for k in P: profilo[k] = max(profilo[k], float(prop.get(k, 0)), key=abs)
            # fenomeni collegati all'ingrediente
            _cur.execute("""SELECT n2.name FROM edges e JOIN nodes n2 ON n2.id=e.to_id
                            WHERE e.from_id=%s AND n2.type='Fenomeno' LIMIT 3""", (nid,))
            for f in _cur.fetchall(): fenomeni.add(f[0])
        if n:
            for k in P: profilo[k] = round(profilo[k], 1)
        _cur.close(); _release_conn(_c)
        # valuto l'equilibrio
        note = []
        dominanti = sorted([(k,v) for k,v in profilo.items() if v >= 6], key=lambda x:-x[1])
        if profilo["grasso"] >= 7 and profilo["acido"] < 3:
            note.append("Molto grasso e poco acido: valuta un tocco acido per alleggerire.")
        if profilo["salato"] >= 8:
            note.append("Sapidita' alta: attenzione al sale totale.")
        if profilo["dolce"] >= 7 and profilo["acido"] < 2 and profilo["amaro"] < 2:
            note.append("Molto dolce senza contrappesi: rischio stucchevole.")
        if not note:
            note.append("Profilo bilanciato: nessuno squilibrio evidente.")
        # food cost stimato (medie €/porzione per tipo ingrediente, orientativo)
        FC = {"carne":4.5,"pesce":5.0,"formaggio":2.5,"verdura":1.0,"frutta":1.2,"spezia":0.5,
              "grasso":1.5,"pasta":0.8,"pane":0.5,"dolce":1.5,"default":1.5}
        fc_tot = 0.0
        for s in scelti:
            sl = str(s).lower()
            cat = "default"
            if any(x in sl for x in ["manzo","vitello","maiale","pollo","agnello","guanciale","pancetta","salume"]): cat="carne"
            elif any(x in sl for x in ["pesce","salmone","tonno","gambero","cozze","branzino","orata","baccal"]): cat="pesce"
            elif any(x in sl for x in ["formaggio","parmigiano","pecorino","mozzarella","grana","gorgonzola"]): cat="formaggio"
            elif any(x in sl for x in ["pomodoro","zucchina","melanzana","peperone","cipolla","carota","insalata","verdura"]): cat="verdura"
            elif any(x in sl for x in ["burro","olio","panna","lardo","strutto"]): cat="grasso"
            fc_tot += FC.get(cat, FC["default"])
        return jsonify({
            "ingredienti": scelti,
            "profilo_sensoriale": {k: v for k, v in profilo.items() if v != 0},
            "note_dominanti": [f"{k} {v}" for k, v in dominanti[:4]],
            "fenomeni_coinvolti": list(fenomeni)[:5],
            "diagnosi_equilibrio": note,
            "food_cost_stimato_eur": round(fc_tot, 2),
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})


def _fab_orchestratore(domanda, lang, account, storico_rc, energia):
    """STEP 2 — Porta B dietro feature flag. Percorso orchestratore per il FAB (non-streaming):
    classifica l'intento e instrada ai motori ESISTENTI via adattatori; la scienza riceve
    grafo + Quaderno (che il FAB oggi non ha). Bufferizza lo stream. Ritorna il dict risposta
    FAB, oppure None per cadere sul percorso attuale (fallback SICURO). L'energia cap e il
    logging restano al chiamante. La quota unificata NON e' cablata (salta_quota=True)."""
    try:
        import orchestratore as _ORC
        import adattatori as _AD
        # storico [{role,content}] -> [{q,r}] (forma attesa dagli adattatori)
        pairs = []; _u = None
        for _m in (storico_rc or []):
            if _m.get("role") == "user":
                _u = _m.get("content")
            elif _m.get("role") == "assistant" and _u is not None:
                pairs.append({"q": _u, "r": _m.get("content")}); _u = None
        ctx = {"domanda": domanda, "lingua": lang or "it",
               "identita": {"account": account, "piano": "free"},
               "storico": pairs, "device_id": account, "turn_id": None}
        r = _ORC.esegui(ctx, _AD.registro(), pull_scienza=_AD.pull_scienza,
                        usa_llm=True, salta_quota=True)
        testo = (r.get("testo") or "").strip()
        widget = []
        for _p in r.get("passi", []):
            _w = _p.get("widget")
            if isinstance(_w, dict): widget.append(_w)
            elif isinstance(_w, list): widget.extend(_w)
        if not testo and not widget:
            return None   # niente di utile -> fallback al percorso attuale
        out = {"risposta": testo, "energia": energia, "autorizzato": True,
               "web": "web" in (r.get("intenti") or []),
               "orchestratore": True, "intenti": r.get("intenti"),
               # lo stato del grounding: un contesto vuoto NON e' grounding riuscito (condizione revisore)
               "stato_grounding": r.get("stato_grounding")}
        if widget:
            out["widget"] = widget
        return out
    except Exception:
        return None   # qualunque errore -> fallback sicuro al percorso attuale (chat viva protetta)


# Chiusura bypass AI (B1): il revisore ha deciso il 13/12 «Chat generalista con ricerca web:
# SPENTA al lancio». L'Assistente Galileo è una chat generalista anonima (anche con ricerca web)
# e il suo tetto giornaliero si conta su un id scelto dal client: resta SPENTO finché la variabile
# d'ambiente ASSISTENTE_GALILEO_ATTIVO non vale esattamente "1". Spento = nessuna chiamata AI,
# nessuna scrittura nel database, nessun consumo del limitatore.
_GALILEO_SPENTO = {
    "errore": "assistente_spento", "autorizzato": False,
    "messaggio": "L'assistente generalista non è disponibile. "
                 "Per le domande sul tuo lavoro usa Chiedi a Matter."}


def _galileo_attivo():
    return os.environ.get("ASSISTENTE_GALILEO_ATTIVO", "").strip() == "1"


@bp.route("/v1/assistente/galileo", methods=["POST"])
def assistente_galileo():
    """ASSISTENTE GALILEO: chat generalista inclusa nell'abbonamento. Modello economico, cap ENERGIA
    per account, degrado gentile, escalation al dominio. Solo testo.
    SPENTO di default (ASSISTENTE_GALILEO_ATTIVO=1 per accenderlo): vedi _GALILEO_SPENTO."""
    from flask import request, jsonify
    if not _galileo_attivo():
        return jsonify(_GALILEO_SPENTO), 403
    import os, psycopg2, json, urllib.request as ur, datetime
    d = request.get_json(force=True) or {}
    domanda = (d.get("domanda") or "").strip()
    account = (device_id_valido(d.get("account_id")) or device_id_valido(request.headers.get("X-Device-Id"))
               or "anon")
    if not domanda:
        return jsonify({"errore": "domanda vuota"}), 400
    # Limitatore AI delle pagine pubbliche (come abbina/quiz/supporto), budget "galileo:"
    from utils import limite_ai_rotta
    _bloccata = limite_ai_rotta("galileo")
    if _bloccata is not None:
        return _bloccata
    # CONTINUITA' CONVERSAZIONALE: lo storico arriva dal frontend. Cap a 6 messaggi e 1500 char
    # ciascuno per tenere il filo senza far esplodere il costo (il costo cresce e viene loggato).
    _storico = d.get("storico") or d.get("history") or []
    _st = []
    if isinstance(_storico, list):
        for _m in _storico[-6:]:
            if not isinstance(_m, dict):
                continue
            _ruolo = (_m.get("role") or _m.get("ruolo") or "").strip()
            _testo = (_m.get("content") or _m.get("testo") or "").strip()
            if _ruolo in ("user", "assistant") and _testo:
                _st.append({"role": _ruolo, "content": _testo[:1500]})
    BUDGET_TOKEN_GIORNO = 16000
    oggi = datetime.date.today().isoformat()
    from db import _get_conn, _release_conn
    conn = None
    try:
        conn = _get_conn(); cur = conn.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS assistente_uso (
                       account TEXT, giorno TEXT, token_usati INT DEFAULT 0, PRIMARY KEY(account,giorno))""")
        cur.execute("SELECT token_usati FROM assistente_uso WHERE account=%s AND giorno=%s", (account, oggi))
        r = cur.fetchone()
        usati = r[0] if r else 0
        stima = int((len(domanda) + sum(len(_m["content"]) for _m in _st)) * 0.3) + 400
        if usati + stima > BUDGET_TOKEN_GIORNO:
            cur.close()
            return jsonify({"autorizzato": False, "energia": "esaurita",
                            "messaggio": "Hai esaurito l'energia dell'Assistente per oggi. Si ricarica a mezzanotte. I motori scientifici (Diagnosi, Composer, Atlante) restano attivi al 100%."})
        resto = BUDGET_TOKEN_GIORNO - usati
        energia = "alta" if resto > BUDGET_TOKEN_GIORNO*0.6 else ("normale" if resto > BUDGET_TOKEN_GIORNO*0.25 else "bassa")
        # ── FEATURE FLAG Porta B (step 2) — OFF di default. Flag off => il codice sottostante
        # (percorso attuale del FAB) resta INTATTO ed e' quello che gira. Rollback = env a off,
        # nessun deploy. L'energia cap (sopra) e' gia' verificato e vale per entrambi i percorsi.
        # Attivazione: globale (MATTER_ORCHESTRATORE_FAB=on) OPPURE solo per un device admin
        # (MATTER_ORCHESTRATORE_FAB_DEVICE=<account/device_id>), per il test UI sicuro richiesto
        # dal revisore senza esporre gli altri utenti. Entrambi assenti = percorso attuale.
        _flag_on = os.environ.get("MATTER_ORCHESTRATORE_FAB", "off").strip().lower() in ("on", "1", "true")
        _flag_dev = os.environ.get("MATTER_ORCHESTRATORE_FAB_DEVICE", "").strip()
        if _flag_on or (_flag_dev and account == _flag_dev):
            _ro = _fab_orchestratore(domanda, request.args.get("lang", "it"), account, _st, energia)
            if _ro is not None:
                # energia cap: scala la stima (il costo REALE lo loggano i motori in ai_usage_log)
                cur.execute("""INSERT INTO assistente_uso (account,giorno,token_usati) VALUES (%s,%s,%s)
                               ON CONFLICT (account,giorno) DO UPDATE SET token_usati=assistente_uso.token_usati+%s""",
                            (account, oggi, stima, stima))
                conn.commit(); cur.close()
                return jsonify(_ro)
            # _ro is None -> fallback: prosegue sul percorso attuale, intatto
        dom_l = domanda.lower()
        di_dominio = any(k in dom_l for k in ["impasto","lievit","fermentaz","maillard","emulsion","coagula",
                         "temperatura di","ph ","brix","abbatt","haccp","conservazione","cottura sottovuoto",
                         "ganache","carbonara","besciamella","perche la","perche il","come mai la"])
        sys_prompt = ("Sei l'Assistente Galileo, un assistente generalista utile, completo e onesto, "
                      "incluso in un'app professionale per la ristorazione. "
                      "Rispondi su QUALSIASI argomento, con la stessa cura di un buon assistente AI: "
                      "spiegazioni complete quando servono, codice quando richiesto (anche articolato), "
                      "passaggi ed esempi. Non puoi generare immagini o file: se te li chiedono, dillo con garbo "
                      "e offri un'alternativa testuale. Non hai accesso al web: per prezzi, notizie, meteo o "
                      "altri dati di oggi dillo in una frase, senza inventarli. "
                      "Sii diretto e vai al punto, senza divagare.")
        # Decisione del titolare (29/12 14:40): nessun testo per l'utente da GPT. Prima: GPT-4o-mini, e per le
        # domande «di oggi» la ricerca web di OpenAI. Ora: ordine unico della chat, solo Anthropic — Haiku
        # (assistente senza piano), poi Sonnet (ai_gateway.route_chat), poi l'errore onesto col codice; la
        # ricerca web è spenta (con Claude: passo separato, dopo un collaudo). La spesa la registra il gateway
        # (ai_usage_log), e l'avviso al titolare se nessun modello risponde.
        import ai_gateway as _GW
        usato_web = False
        _esito_g = {}
        try:
            risposta = _GW.route_chat(domanda, history=_st, modello=_GW._MODEL_HAIKU, sistema=sys_prompt,
                                      esito=_esito_g)
        except Exception:
            risposta = None
        if _GW.testo_senza_contenuto(risposta):
            from routes.chat import messaggio_onesto_senza_risposta
            cur.close()
            _d = messaggio_onesto_senza_risposta(_esito_g, "it", "/v1/assistente/galileo: nessuna risposta AI")
            return jsonify({"errore": _d["codice"], **_d, "energia": energia, "autorizzato": True}), 503
        token_reali = stima
        cur.execute("""INSERT INTO assistente_uso (account,giorno,token_usati) VALUES (%s,%s,%s)
                       ON CONFLICT (account,giorno) DO UPDATE SET token_usati=assistente_uso.token_usati+%s""",
                    (account, oggi, token_reali, token_reali))
        conn.commit(); cur.close()
        out = {"risposta": risposta, "energia": energia, "autorizzato": True, "web": usato_web}
        if di_dominio:
            # Galileo NON rifiuta il dominio: risponde e trasferisce con contesto (#232)
            out["trasferimento_dominio"] = {
                "testo": "Per una diagnosi completa con fenomeni, temperature e Scheda Scienza, apri Chiedi a Matter.",
                "contesto": {"domanda": domanda}
            }
        return jsonify(out)
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500
    finally:
        if conn is not None:
            try: conn.rollback()
            except Exception: pass
            _release_conn(conn)


@bp.route("/v1/planner/lista-ordini", methods=["POST"])
def planner_lista_ordini():
    """OUTPUT KILLER del Planner (Rule #159): dato un insieme di ricette + coperti, aggrega gli
    ingredienti in LISTA ORDINI (kg/L per ingrediente), applicando il yield (resa) di Matter.
    Somma le quantita', converte, depura con lo scarto. Il painkiller che sostituisce l'Excel."""
    from flask import request, jsonify
    import psycopg2 as _pg, json as _j, re as _re
    d = request.get_json(force=True) or {}
    ricette_ids = d.get("ricette", [])   # lista di id o nomi ricetta
    coperti = int(d.get("coperti", 1))    # moltiplicatore volume
    if not ricette_ids:
        return jsonify({"errore": "servono ricette"}), 400
    def _num(q):
        try:
            m = _re.search(r"[\d.,]+", str(q));  return float(m.group(0).replace(",", ".")) if m else 0
        except: return 0
    # normalizzo unita' a grammi/ml (base)
    def _to_base(qty, unita):
        u = (unita or "").lower().strip()
        if u in ("kg","l"): return qty*1000, ("g" if u=="kg" else "ml")
        if u in ("g","ml","gr"): return qty, ("g" if u in ("g","gr") else "ml")
        return qty, u  # pezzi, q.b., ecc.
    try:
        _c = _pg.connect(DATABASE_URL); _cur = _c.cursor()
        aggregato = {}  # nome_ing -> {qty_base, unita, ricette:set}
        ricette_trovate = []
        for rid in ricette_ids:
            _cur.execute("SELECT nome, ingredienti, porzioni FROM ricette WHERE id=%s OR LOWER(nome)=LOWER(%s) LIMIT 1", (str(rid), str(rid)))
            r = _cur.fetchone()
            if not r: continue
            nome_ric, ingr, porz = r
            ricette_trovate.append(nome_ric)
            ingr_list = ingr if isinstance(ingr, list) else (_j.loads(ingr) if ingr else [])
            # porzioni base della ricetta (default 1)
            pbase = _num(porz) or 1
            fattore = coperti / pbase if pbase else coperti
            for ing in ingr_list:
                nome_i = (ing.get("nome") or "").strip()
                if not nome_i: continue
                q = _num(ing.get("quantita")) * fattore
                if q <= 0: continue
                qb, ub = _to_base(q, ing.get("unita"))
                key = nome_i.lower()
                if key not in aggregato:
                    aggregato[key] = {"nome": nome_i, "qty": 0, "unita": ub, "ricette": set()}
                if aggregato[key]["unita"] == ub:
                    aggregato[key]["qty"] += qb
                aggregato[key]["ricette"].add(nome_ric)
        # applico il yield di Matter (compro di piu' per lo scarto) e converto a kg/L
        lista = []
        for key, v in aggregato.items():
            # cerco yield dell'ingrediente
            _cur.execute("""SELECT data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                            AND LOWER(name) LIKE %s AND (data->>'operativo') IS NOT NULL LIMIT 1""", (f"%{key}%",))
            ry = _cur.fetchone()
            yld = 100
            if ry:
                dd = ry[0] if isinstance(ry[0], dict) else _j.loads(ry[0])
                yld = dd.get("operativo", {}).get("yield", 100)
            qty_da_comprare = v["qty"] / (yld/100) if yld else v["qty"]
            # converto a kg/L se grande
            unita = v["unita"]; q = qty_da_comprare
            if unita == "g" and q >= 1000: q, unita = q/1000, "kg"
            elif unita == "ml" and q >= 1000: q, unita = q/1000, "L"
            lista.append({"ingrediente": v["nome"], "quantita": round(q, 2), "unita": unita,
                          "yield_applicato": yld, "in_ricette": list(v["ricette"])[:5]})
        lista.sort(key=lambda x: -x["quantita"])
        _cur.close(); _release_conn(_c)
        return jsonify({
            "coperti": coperti,
            "ricette_incluse": ricette_trovate,
            "lista_ordini": lista,
            "n_ingredienti": len(lista),
            "nota": "Quantita' gia' maggiorate dello scarto (yield Matter). Pronte per l'ordine.",
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


# ═══ SCOPERTA MOLECOLARE SPIEGATA (Costituzione #453: mostra il PERCHE, non solo il risultato) ═══
# Dizionario dei composti aromatici principali: cosa sono, note, cosa fanno in cottura.
_COMPOSTI_SPIEGATI = {
    # nomi REALI dal grafo (Ahn) -> spiegazione scientifica. Nota aromatica + comportamento in cottura.
    "nonanal": {"nome_it": "nonanale", "note": "agrume, sapone, verde-grasso", "cottura": "aldeide da ossidazione dei grassi; nota fresca che si sviluppa a crudo, si degrada col calore forte"},
    "1-octanol": {"nome_it": "1-ottanolo", "note": "agrume, rosa, grasso", "cottura": "alcol grasso, nota delicata; stabile a cotture moderate"},
    "1-esanolo": {"nome_it": "1-esanolo", "note": "erba, verde, resina", "cottura": "tipico dei vegetali freschi; diminuisce col calore"},
    "isoamyl alcohol": {"nome_it": "alcol isoamilico", "note": "malto, whisky, fruttato", "cottura": "prodotto dalla fermentazione; nota tipica di pane e bevande fermentate"},
    "3-metilbutanale": {"nome_it": "3-metilbutanale", "note": "malto, cioccolato, tostato", "cottura": "si sviluppa con Maillard nella tostatura; nota di cotto/maltato"},
    "ottanale": {"nome_it": "ottanale", "note": "agrume, grasso, sapone", "cottura": "aldeide da grassi; nota fresca-agrumata, si sviluppa a crudo"},
    "1-octen-3-olo": {"nome_it": "1-octen-3-olo", "note": "fungo, terroso, umido", "cottura": "la classica nota di fungo; si intensifica nella cottura dei funghi"},
    "phenylacetaldehyde": {"nome_it": "feniacetaldeide", "note": "miele, rosa, floreale-dolce", "cottura": "si sviluppa con Maillard; nota mielata nel pane e nel miele"},
    "fenolo": {"nome_it": "fenolo", "note": "affumicato, medicinale, speziato", "cottura": "prodotto da affumicatura e tostatura"},
    "2-metilbutanale": {"nome_it": "2-metilbutanale", "note": "cacao, mandorla, tostato", "cottura": "nota Maillard, si sviluppa nella tostatura di cacao e caffe"},
    "alpha terpineol": {"nome_it": "alfa-terpineolo", "note": "lilla, floreale, agrumato", "cottura": "terpene floreale; volatile, meglio a fine cottura"},
    "trans-2-esenale": {"nome_it": "trans-2-esenale", "note": "mela verde, foglia, erba", "cottura": "la nota verde per eccellenza; tipica del crudo, si perde col calore"},
    "cis-3-esen-1-olo": {"nome_it": "cis-3-esenolo", "note": "erba tagliata, verde intenso", "cottura": "il profumo dell'erba fresca; volatilissimo, solo a crudo"},
    "dimetilsolfuro": {"nome_it": "dimetilsolfuro", "note": "mais cotto, verdura bollita, marino", "cottura": "si sviluppa nella cottura di verdure e crostacei"},
    "gamma-esalattone": {"nome_it": "gamma-esalattone", "note": "cocco, cremoso, dolce", "cottura": "lattone; nota dolce-cremosa stabile al calore"},
    "beta-pinene": {"nome_it": "beta-pinene", "note": "pino, resina, fresco", "cottura": "terpene delle erbe aromatiche; volatile"},
    "ethyl acetate": {"nome_it": "acetato di etile", "note": "frutta matura, solvente, dolce", "cottura": "estere della fermentazione; nota fruttata"},
    "2-pentilfurano": {"nome_it": "2-pentilfurano", "note": "verde-fagiolo, terroso", "cottura": "da ossidazione dei grassi, nota di legumi cotti"},
    "alcool feniletilico": {"nome_it": "alcol feniletilico", "note": "rosa, miele, floreale", "cottura": "nota floreale-mielata; stabile"},
    "acido caprilico": {"nome_it": "acido caprilico", "note": "grasso, formaggio, cera", "cottura": "acido grasso; nota lattica-caprina"},
    "hexanoic acid": {"nome_it": "acido esanoico", "note": "formaggio, grasso, pungente", "cottura": "nota di formaggio stagionato e grasso"},
    "2 heptanone": {"nome_it": "2-eptanone", "note": "formaggio blu, speziato, frutta", "cottura": "chetone; nota di formaggio erborinato"},
    "linalool": {"nome_it": "linalolo", "note": "floreale, agrumato, lavanda", "cottura": "volatile, si perde con cotture lunghe; meglio a fine cottura"},
    "eugenol": {"nome_it": "eugenolo", "note": "chiodi di garofano, speziato, legnoso", "cottura": "resistente al calore, tipico delle spezie"},
    "hexanal": {"nome_it": "esanale", "note": "erba, verde, mela verde", "cottura": "nota verde del crudo; diminuisce col calore"},
    "vanillin": {"nome_it": "vanillina", "note": "vaniglia, dolce, balsamico", "cottura": "stabile al calore, si sviluppa in tostatura e cottura del pane"},
    "furaneol": {"nome_it": "furaneolo", "note": "caramello, fragola, frutta cotta", "cottura": "si sviluppa col calore (Maillard e caramellizzazione)"},
    "limonene": {"nome_it": "limonene", "note": "agrume, fresco", "cottura": "volatile, nelle scorze di agrumi; si perde col calore"},
    "benzaldehyde": {"nome_it": "benzaldeide", "note": "mandorla amara, ciliegia", "cottura": "si sviluppa in frutta a nocciolo e mandorle"},
}

@bp.route("/v1/scoperta/<ingrediente>")
def scoperta_molecolare(ingrediente):
    """Il molecolare come SPIEGAZIONE (non suggeritore): se arriva ?con=<altro>, spiega PERCHE quella
    coppia funziona a livello di composti. Senza, spiega che il molecolare e' la scienza sotto, non un suggeritore."""
    from flask import request, jsonify
    import os, psycopg2, json as _js
    con = request.args.get("con","").strip()
    if not con:
        return jsonify({"ingrediente":ingrediente,"spiegazione_disponibile":False,
                        "nota":"Il molecolare spiega PERCHE due ingredienti funzionano insieme (composti condivisi). Scegli una coppia."})
    try:
        from db import connessione
        with connessione() as conn:
            cur = conn.cursor()
            # composti dei due
            def _composti(nome):
                cur.execute("SELECT id FROM nodes WHERE type IN ('Ingrediente','Prodotto') AND LOWER(name)=LOWER(%s) LIMIT 1",(nome,))
                r=cur.fetchone()
                if not r: return None, set()
                cur.execute("SELECT to_id FROM edges WHERE from_id=%s AND relation='contiene_composto'",(r[0],))
                return r[0], set(x[0] for x in cur.fetchall())
            id1,c1=_composti(ingrediente); id2,c2=_composti(con)
            if not c1 or not c2:
                cur.close()
                return jsonify({"coppia":[ingrediente,con],"spiegazione_disponibile":False,"nota":"Composti non mappati per questa coppia."})
            cond=c1&c2
            # nomi dei composti condivisi + spiegazione
            spieg=[]
            for comp_id in list(cond)[:6]:
                cur.execute("SELECT name FROM nodes WHERE id=%s",(comp_id,))
                cn=cur.fetchone()
                if cn:
                    key=cn[0].lower().replace(" ","_").replace("-","_")
                    for k,v in _COMPOSTI_SPIEGATI.items():
                        if k in key or key in k:
                            spieg.append(v); break
            cur.close()
        return jsonify({"coppia":[ingrediente,con],"spiegazione_disponibile":len(cond)>=2,
                        "composti_condivisi":len(cond),"perche":spieg[:4],
                        "nota":"Ecco perche funzionano insieme (a livello di composti aromatici)." if cond else "Pochi composti in comune."})
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)})

def _lang_valida(req):
    """Lingua richiesta, normalizzata. Solo it/en/es; tutto il resto -> it."""
    l = (req.args.get("lang") or "it").strip().lower()
    return l if l in ("it", "en", "es") else "it"


def _vista_protocollo_lingua(dd, lang):
    """Sovrappone le traduzioni data['i18n'][lang] sui campi italiani del protocollo.
    FILL-ONLY: ogni campo tradotto mancante resta in italiano (niente buchi, niente
    italiano inventato). NON muta dd (ritorna una copia superficiale). I campi con
    numeri/unita/struttura (bersaglio, fenomeni, ingredienti) restano IT: il worker
    non li traduce e questo helper non li tocca."""
    if lang == "it":
        return dd
    i18n = dd.get("i18n") or {}
    tr = i18n.get(lang) if isinstance(i18n, dict) else None
    if not isinstance(tr, dict) or not tr:
        return dd
    out = dict(dd)
    # campi testuali semplici
    for k in ("ipotesi", "variabile_critica", "punto_critico_originale",
              "il_punto", "cosa_voglio_ottenere"):
        v = tr.get(k)
        if isinstance(v, str) and v.strip():
            out[k] = v
    # sensori: merge per-chiave (preserva chiavi non tradotte)
    sens_tr = tr.get("sensori")
    if isinstance(sens_tr, dict) and isinstance(out.get("sensori"), dict):
        merged = dict(out["sensori"])
        for kk, vv in sens_tr.items():
            if isinstance(vv, str) and vv.strip():
                merged[kk] = vv
        out["sensori"] = merged
    # diagnosi: merge per-indice (preserva chiavi extra e la lunghezza originale)
    diag_tr = tr.get("diagnosi")
    diag_it = out.get("diagnosi")
    if isinstance(diag_tr, list) and isinstance(diag_it, list) and len(diag_tr) == len(diag_it):
        nuova = []
        for orig, t in zip(diag_it, diag_tr):
            if isinstance(orig, dict) and isinstance(t, dict):
                m = dict(orig)
                for kk in ("sintomo", "causa", "correzione"):
                    vv = t.get(kk)
                    if isinstance(vv, str) and vv.strip():
                        m[kk] = vv
                nuova.append(m)
            else:
                nuova.append(orig)
        out["diagnosi"] = nuova
    return out


@bp.route("/v1/protocolli")
def lista_protocolli():
    """Lista dei protocolli (gli esperimenti). Filtro opzionale per disciplina e ricerca per nome."""
    from flask import request, jsonify
    import os, psycopg2, json
    disc = request.args.get("disc", "")
    q = request.args.get("q", "")
    lang = _lang_valida(request)
    limit = min(int(request.args.get("limit", "50")), 200)
    try:
        from db import connessione
        with connessione() as conn:
            cur = conn.cursor()
            sql = "SELECT id, name, data FROM nodes WHERE type='Protocollo'"
            params = []
            if disc:
                sql += " AND data->>'disciplina' = %s"; params.append(disc)
            if q:
                sql += " AND LOWER(name) LIKE %s"; params.append("%"+q.lower()+"%")
            sql += " ORDER BY name LIMIT %s"; params.append(limit)
            cur.execute(sql, params)
            protocolli = []
            for pid, nome, data in cur.fetchall():
                dd = data if isinstance(data, dict) else (json.loads(data) if data else {})
                dd = _vista_protocollo_lingua(dd, lang)
                ip = dd.get("il_punto") or {}
                protocolli.append({
                    "id": pid, "nome": nome, "disciplina": dd.get("disciplina",""),
                    # nuovi
                    "cosa_voglio_ottenere": dd.get("cosa_voglio_ottenere") or dd.get("ipotesi",""),
                    "il_punto": ip,
                    "tipo_punto": ip.get("tipo",""),
                    "ingredienti": dd.get("ingredienti") or dd.get("reagenti",[]),
                    "n_ingredienti": len(dd.get("ingredienti") or dd.get("reagenti",[])),
                    # vecchi (compatibilita)
                    "ipotesi": dd.get("ipotesi",""),
                    "variabile_critica": dd.get("variabile_critica",""),
                    "bersaglio": dd.get("bersaglio",{}),
                    "n_reagenti": len(dd.get("reagenti",[])),
                    "fenomeni": [{"nome": f.get("nome"), "slug": f.get("slug") or f.get("fenomeno_id")} if isinstance(f,dict) else {"nome": f} for f in dd.get("fenomeni",[])],
                    "origine": ("canonica" if any(str(pid).startswith(px) for px in ("ric-cls","ric-base","ric-iba")) else "variante"),
                    "verificato": dd.get("verificato", None),
                })
            # conteggio totale per disciplina
            cur.execute("SELECT data->>'disciplina' d, COUNT(*) FROM nodes WHERE type='Protocollo' GROUP BY d ORDER BY COUNT(*) DESC")
            per_disc = {(r[0] or "senza"): r[1] for r in cur.fetchall()}
            cur.close()
        return jsonify({"protocolli": protocolli, "totale_mostrati": len(protocolli), "per_disciplina": per_disc})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})


@bp.route("/v1/ingrediente/<ingrediente>/protocolli")
def protocolli_di_ingrediente(ingrediente):
    """PROTOCOL HUB (65C #429): dato un ingrediente, gli ESPERIMENTI che puoi fare con esso.
    Ordinati per RILEVANZA: prima dove l'ingrediente è PROTAGONISTA (reagente #1 per massa),
    poi gli altri. Non una scheda: un laboratorio. Usa gli archi usa_reagente."""
    from flask import jsonify, request
    import json, re
    def _massa_g(q, u):
        try: v = float(str(q).replace(",", "."))
        except Exception: return 0.0
        u = (u or "").strip().lower()
        if u in ("kg", "l"): return v * 1000.0
        if u in ("g", "ml"): return v
        return 0.0  # spicchi/gambo/pizzico: non contano per la massa dominante
    def _radice(s):
        s = re.sub(r"[^a-zàèéìòù ]", "", (s or "").lower()).strip()
        return s[:6] if len(s) >= 6 else s
    def _protagonista(ing_nome, reagenti):
        if not reagenti: return False
        rad = _radice(ing_nome); masse = []; mia = -1.0
        for rr in reagenti:
            nm = (rr.get("nome") if isinstance(rr, dict) else rr) or ""
            m = _massa_g(rr.get("quantita") if isinstance(rr, dict) else None,
                         rr.get("unita") if isinstance(rr, dict) else None)
            masse.append(m)
            rn = _radice(nm)
            if rad and (rad in nm.lower() or (rn and rn in (ing_nome or "").lower())):
                mia = max(mia, m)
        return mia > 0 and masse and mia >= max(masse)
    try:
        from db import connessione
        with connessione() as conn:
            cur = conn.cursor()
            # trovo il nodo ingrediente, tollerante a plurale/accenti (come la scheda):
            # 'carciofi'->'carciofo', 'caffe'->'caffè'. Stesso _varianti_nome di routes/misc.
            from routes.misc import _varianti_nome, _senza_accenti
            # Risolvo l'ingrediente a TUTTI i nodi che portano quel nome, non a uno solo.
            # Il grafo ha nodi-gemelli (es. 'branzino' = ahn_sea_bass + ing-branzino): un
            # protocollo puo' essere collegato a un gemello diverso da quello che la scheda
            # aprirebbe con LIMIT 1, e cosi' "Cosa ci fai" risultava vuoto pur esistendo gli
            # esperimenti. Raccogliere tutti i nodi fa emergere gli esperimenti nascosti.
            # Read-only, additivo: senza gemelli raccoglie l'unico nodo (identico a prima).
            ids = []; ing_nome = None; _visti = set()
            for _v in _varianti_nome(ingrediente):
                cur.execute("""SELECT id, name FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                           AND LOWER(name)=LOWER(%s)""", (_v,))
                for _id, _nm in cur.fetchall():
                    if _id not in _visti:
                        _visti.add(_id); ids.append(_id)
                        if ing_nome is None: ing_nome = _nm
            if not ids:
                # fallback accenti: il nodo ha accenti che la query non ha ('caffe'->'caffè')
                _base = _senza_accenti(ingrediente).lower()
                if len(_base) >= 3:
                    cur.execute("""SELECT id, name FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                               AND LOWER(name) LIKE %s AND name NOT LIKE %s ORDER BY LENGTH(name) ASC LIMIT 20""",
                               (_base[:4]+"%", "%(%"))
                    for _row in cur.fetchall():
                        if _senza_accenti(_row[1]).lower() == _base and _row[0] not in _visti:
                            _visti.add(_row[0]); ids.append(_row[0])
                            if ing_nome is None: ing_nome = _row[1]
            if not ids: cur.close(); return jsonify({"errore":"ingrediente non trovato"}), 404
            # candidati da TUTTI i nodi-gemelli (DISTINCT deduplica un protocollo legato a piu' gemelli)
            cur.execute("""SELECT DISTINCT n.id, n.name, n.data FROM edges e JOIN nodes n ON n.id=e.from_id
                       WHERE e.to_id = ANY(%s) AND e.relation='usa_reagente' AND n.type='Protocollo'
                       ORDER BY n.name LIMIT 150""", (ids,))
            cand = []
            for pid, nome, data in cur.fetchall():
                dd = data if isinstance(data, dict) else (json.loads(data) if data else {})
                try: prot = _protagonista(ing_nome, dd.get("reagenti") or dd.get("ingredienti") or [])
                except Exception: prot = False
                cand.append((prot, (nome or "").lower(), {
                    "id": pid, "nome": nome, "disciplina": dd.get("disciplina",""),
                    "ipotesi": dd.get("ipotesi",""), "bersaglio": dd.get("bersaglio",{}),
                    "fenomeni": [ (f.get("nome") if isinstance(f, dict) else f) for f in dd.get("fenomeni",[]) ],
                    "protagonista": prot,
                }, (pid, nome, data)))
            # protagonisti prima, poi per nome; cap a 32
            cand.sort(key=lambda t: (0 if t[0] else 1, t[1]))
            esperimenti = [c[2] for c in cand[:32]]
            # ?dettagli=1 (lab-veloce 25/12): le schede complete dei 32 nella stessa risposta, al posto
            # di 32 chiamate a /v1/protocollo/<id>. Stesso contenuto (stessa funzione), lingua it come
            # la rotta singola chiamata dal Lab. Senza il parametro la risposta e' identica a prima.
            dettagli = None
            if request.args.get("dettagli") == "1":
                try:
                    dettagli = _dettagli_in_blocco(cur, [c[3] for c in cand[:32]], _lang_valida(request))
                except Exception:
                    dettagli = None   # il client ripiega sulle chiamate singole
            cur.close()
        risp = {
            "ingrediente": ing_nome,
            "esperimenti": esperimenti,
            "n_esperimenti": len(esperimenti),
            "n_totali": len(cand),
            "nota": "Gli esperimenti che puoi fare con questo ingrediente. Non una scheda: un laboratorio."
        }
        if dettagli is not None:
            risp["dettagli"] = dettagli
        return jsonify(risp)
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})


def _dettaglio_protocollo(pid, nome, raw, lang, dati_fenomeno):
    """La scheda di un protocollo, nella forma di /v1/protocollo/<id>. Una sola funzione per la
    rotta singola e per i dettagli in blocco del Lab (lab-veloce 25/12): stesso contenuto per
    costruzione. `dati_fenomeno(fid)` restituisce il data del nodo-fenomeno o None."""
    import json
    dd = raw if isinstance(raw, dict) else json.loads(raw)
    dd = _vista_protocollo_lingua(dd, lang)
    # arricchisco i fenomeni con la loro causalita (per il Composer/Diagnosi nella scheda)
    fenomeni_ricchi = []
    for f in dd.get("fenomeni", []):
        if isinstance(f, str):
            f = {"nome": f}
        # lo slug puo stare in fenomeno_id (vecchio) o slug (il collegamento nuovo)
        fid = f.get("fenomeno_id") or f.get("slug")
        fen = {"nome": f.get("nome"), "causalita": f.get("causalita"), "slug": fid}
        if fid:
            fdd = dati_fenomeno(fid)
            if fdd is not None:
                if fen["causalita"] is None:
                    fen["causalita"] = fdd.get("causalita")
        fenomeni_ricchi.append(fen)
    # NUOVO SCHEMA (compatibilita: i campi vecchi restano, i nuovi derivano)
    bers = dd.get("bersaglio",{}) or {}
    il_punto = dd.get("il_punto")  # se gia convertito, usa quello
    if not il_punto:
        # deriva il_punto dal bersaglio vecchio (euristica provvisoria, la ri-curatela lo raffina)
        val = str(bers.get("valore","")).strip()
        seg = dd.get("segnale") or (dd.get("sensori",{}) if isinstance(dd.get("sensori"),str) else "")
        if val and seg:
            il_punto = {"tipo":"misto","bersaglio":bers,"segnale":seg}
        elif val:
            il_punto = {"tipo":"bersaglio","bersaglio":bers,"segnale":""}
        elif seg:
            il_punto = {"tipo":"segnale","bersaglio":None,"segnale":seg}
        else:
            il_punto = {"tipo":"non_definito","bersaglio":None,"segnale":""}
    return {
        "id": pid, "nome": nome,
        "disciplina": dd.get("disciplina",""),
        # --- NUOVO SCHEMA ---
        "cosa_voglio_ottenere": dd.get("cosa_voglio_ottenere") or dd.get("ipotesi",""),
        "principio": dd.get("principio",""),
        "variabile_critica": dd.get("variabile_critica",""),
        "il_punto": il_punto,
        "errori": dd.get("errori",[]),
        "ingredienti": dd.get("ingredienti") or dd.get("reagenti",[]),
        "fenomeni": fenomeni_ricchi,
        "origine": ("canonica" if any(str(pid).startswith(px) for px in ("ric-cls","ric-base","ric-iba")) else "variante"),
        "classificazione_qualita": dd.get("classificazione_qualita",""),
        # --- VECCHI (compatibilita, non rompere il frontend attuale) ---
        "ipotesi": dd.get("ipotesi",""),
        "bersaglio": bers,
        "bersaglio_fonte": dd.get("bersaglio_fonte",""),
        "reagenti": dd.get("reagenti",[]),
        "sensori": dd.get("sensori",{}),
        "diagnosi": dd.get("diagnosi",[]),
        "punto_critico": dd.get("punto_critico_originale",""),
        "verificato": dd.get("verificato"),
        "stato_epistemico": _stato_epistemico(dd),
        "deriva_da_ricetta": dd.get("deriva_da_ricetta",""),
    }


def _dettagli_in_blocco(cur, righe, lang):
    """Dettagli di piu' protocolli con DUE query in tutto (i protocolli li ha gia' letti chi chiama,
    i nodi-fenomeno in una query sola). righe = [(id, nome, data)]. Un protocollo che non si
    riesce a comporre resta fuori: il client lo chiede alla rotta singola, come prima."""
    import json
    fids = set()
    for _pid, _nm, raw in righe:
        try:
            dd = raw if isinstance(raw, dict) else json.loads(raw)
            for f in (dd.get("fenomeni") or []):
                if isinstance(f, dict):
                    fid = f.get("fenomeno_id") or f.get("slug")
                    if fid: fids.add(fid)
        except Exception:
            pass
    fen_data = {}
    if fids:
        cur.execute("SELECT id, data FROM nodes WHERE id = ANY(%s)", (list(fids),))
        for fid, fraw in cur.fetchall():
            try:
                fen_data[fid] = fraw if isinstance(fraw, dict) else json.loads(fraw)
            except Exception:
                fen_data[fid] = None
    def _fenomeno(fid):
        if fid not in fen_data:
            return None
        fdd = fen_data[fid]
        if fdd is None:
            raise ValueError("fenomeno illeggibile")
        return fdd
    out = {}
    for pid, nome, raw in righe:
        try:
            out[pid] = _dettaglio_protocollo(pid, nome, raw, lang, _fenomeno)
        except Exception:
            continue
    return out


@bp.route("/v1/protocollo/<pid>")
def leggi_protocollo(pid):
    """La SCHEDA PROTOCOLLO completa (per il frontend, board design 3). Tutti i campi dell'esperimento:
    ipotesi, variabile critica, bersaglio, reagenti, fenomeni (con causalita), sensori, diagnosi."""
    from flask import jsonify, request
    import json
    try:
        from db import connessione
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, name, data FROM nodes WHERE id=%s", (pid,))
            r = cur.fetchone()
            if not r: cur.close(); return jsonify({"errore":"protocollo non trovato"}), 404
            def _fenomeno(fid):
                cur.execute("SELECT data FROM nodes WHERE id=%s", (fid,))
                fr = cur.fetchone()
                if not fr:
                    return None
                return fr[0] if isinstance(fr[0], dict) else json.loads(fr[0])
            scheda = _dettaglio_protocollo(r[0], r[1], r[2], _lang_valida(request), _fenomeno)
            cur.close()
        return jsonify(scheda)
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})


def _stato_epistemico(dd, ha_evidence=False):
    """Calcola il badge epistemico (richiesta frontend): Canon/Verificato/Scoperta/Esperimento."""
    v = dd.get("verificato")
    if ha_evidence and v: return "Canon"
    if v is True: return "Verificato"
    if v is None: return "Esperimento"
    return "Esperimento"

@bp.route("/v1/esperimento-del-giorno")
def esperimento_del_giorno():
    """La Home apre con UN esperimento COMPLETO (ipotesi+variabile+bersaglio+sensore), rotante sul giorno."""
    from flask import jsonify
    import os, psycopg2, json, datetime
    try:
        from db import connessione
        with connessione() as conn:
            cur = conn.cursor()
            # R-ESPERIMENTO (fix): una preparazione CANONICA con il_punto pieno e cosa_voglio_ottenere.
            # Questi garantiscono una scheda vera (non "in arrivo"). I vecchi campi (ipotesi/procedimento) nel
            # formato nuovo sono vuoti, per questo il filtro di prima dava 0.
            cur.execute("""SELECT id, name, data FROM nodes WHERE type='Protocollo'
                       AND (id LIKE 'ric-cls%%' OR id LIKE 'ric-base%%' OR id LIKE 'ric-iba%%')
                       AND data->'il_punto' IS NOT NULL
                       AND LENGTH(COALESCE(data->>'cosa_voglio_ottenere','')) > 10
                       ORDER BY id""")
            completi = cur.fetchall()
            if not completi:
                cur.close()
                return jsonify({"errore":"nessun protocollo completo ancora"}), 404
            # rotazione deterministica sul giorno dell'anno
            giorno = datetime.date.today().toordinal()
            scelto = completi[giorno % len(completi)]
            dd = scelto[2] if isinstance(scelto[2], dict) else json.loads(scelto[2])
            cur.close()
        return jsonify({
            "id": scelto[0], "nome": scelto[1],
            "cosa_voglio_ottenere": dd.get("cosa_voglio_ottenere",""),
            "il_punto": dd.get("il_punto",{}),
            "ipotesi": dd.get("ipotesi"), "variabile_critica": dd.get("variabile_critica"),
            "bersaglio": dd.get("bersaglio",{}), "sensori": dd.get("sensori",{}),
            "disciplina": dd.get("disciplina",""),
            "origine": "canonica",
            "stato_epistemico": _stato_epistemico(dd),
            "totale_completi": len(completi),
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})


@bp.route("/v1/diagnosi", methods=["POST"])
def diagnosi_interattiva():
    """DIAGNOSI (board 6, la schermata che vende): sintomo -> fenomeno -> cause (dalla causalita) -> patch.
    Motore: usa la causalita dei fenomeni + le diagnosi dei protocolli. Due tempi lato frontend."""
    from flask import request, jsonify
    import os, psycopg2, json
    body = request.get_json(silent=True) or {}
    sintomo = (body.get("sintomo") or "").strip()
    disciplina = body.get("disciplina","")
    protocollo_id = body.get("protocollo_id","")
    # CONTESTO: se arriva da una preparazione (Banco "Non torna?"), uso la sua disciplina + fenomeni -> diagnosi mirata
    contesto_prep = None
    if protocollo_id:
        try:
            import os as _os, psycopg2 as _pg, json as _j
            _c = _pg.connect(_os.environ["DATABASE_URL"]); _cu=_c.cursor()
            _cu.execute("SELECT name, data FROM nodes WHERE id=%s AND type='Protocollo'", (protocollo_id,))
            _r=_cu.fetchone()
            if _r:
                _dd=_r[1] if isinstance(_r[1],dict) else _j.loads(_r[1])
                contesto_prep = {"nome":_r[0], "disciplina":_dd.get("disciplina",""),
                                 "fenomeni":[f.get("nome") if isinstance(f,dict) else f for f in _dd.get("fenomeni",[])]}
                if not disciplina and _dd.get("disciplina"): disciplina = _dd.get("disciplina")
            _cu.close();_c.close()
        except Exception as _ctx_err:
            print(f"[API diagnosi] contesto protocollo non caricato: {_ctx_err}", flush=True)
    if not sintomo: return jsonify({"errore":"manca il sintomo"}), 400
    # Limitatore AI delle pagine pubbliche (come abbina/quiz/supporto), budget "diagnosi:"
    from utils import limite_ai_rotta
    _bloccata = limite_ai_rotta("diagnosi")
    if _bloccata is not None:
        return _bloccata
    # DEDUCO la disciplina dal sintomo se non fornita (fix routing: "cornicione" e panificazione, non vino)
    if not disciplina:
        _sl = sintomo.lower()
        _MAP = [
            ("panificazione", ["cornicione","impasto","lievito","lievitazione","pane","pizza","focaccia",
                                "pasta madre","maglia glutinica","alveolatura","crosta","mollica","staglio",
                                "incordatura","idratazione","farina","biga","poolish","pieghe","bulk"]),
            ("pasticceria", ["crema","meringa","ganache","pan di spagna","frolla","choux","caramello","glassa",
                             "bavarese","mousse","temperaggio","cioccolato","lievitato dolce","pasticcera","zabaione"]),
            ("bar", ["cocktail","drink","negroni","spritz","sour","shake","diluizione","gin","vermouth",
                     "amaro","bitter","garnish","espuma albume","clarificazione cocktail"]),
            ("gelateria", ["gelato","sorbetto","mantecazione","overrun","pac","pod","cristalli ghiaccio","spatolabilita"]),
            ("caffetteria", ["espresso","caffe","estrazione caffe","macinatura","crema caffe","tds caffe","moka","barista"]),
            ("vino", ["vino","mosto","vinificazione","fermentazione alcolica vino","svinatura","malolattica","solfiti"]),
            ("birra", ["birra","mosto birra","luppolo","ammostamento","cotta","fermentazione birra"]),
            ("cucina", ["carne","pesce","salsa","maionese","brodo","rosolatura","brasato","sous vide","emulsione salsa",
                        "cottura","fondo","riduzione","soffritto","marinatura","frittura"]),
        ]
        for _disc, _parole in _MAP:
            if any(_p in _sl for _p in _parole):
                disciplina = _disc; break
    key = os.environ.get("ANTHROPIC_API_KEY","")   # arricchimento AI: Haiku → Sonnet (mai GPT)
    from db import _get_conn, _release_conn
    conn = None
    try:
        conn = _get_conn(); cur = conn.cursor()
        # 1. cerco nelle DIAGNOSI dei protocolli un sintomo simile (patrimonio esistente)
        # LOTTO 13: tutti i protocolli con diagnosi (prima LIMIT 500 senza ordine su ~600: alcuni
        # restavano fuori a caso). Match col patrimonio: parole senza punteggiatura, verbi generici
        # deboli, nome del protocollo, filtro per ingrediente e per disciplina (_cause_dal_patrimonio).
        cur.execute("""SELECT name, data FROM nodes WHERE type='Protocollo' AND data->'diagnosi' IS NOT NULL LIMIT 5000""")
        sint_l = sintomo.lower()
        _protocolli = []
        for nome, data in cur.fetchall():
            _protocolli.append((nome, data if isinstance(data, dict) else json.loads(data)))
        # `sintomo` di ogni causa = il sintomo della ricetta che ha fatto match: è il NESSO.
        cause_trovate = _cause_dal_patrimonio(sintomo, disciplina, _protocolli, limite=5)
        cause_ctx = json.dumps(cause_trovate[:5],ensure_ascii=False) if cause_trovate else "nessuna nel patrimonio"
        risultato = {"sintomo_interpretato":sintomo,"fenomeno":"","cause":[],"sensori_da_controllare":[]}
        # ONESTA' DEI DATI: le cause del PATRIMONIO (da fonte) vanno SEMPRE nella risposta, anche
        # senza AI. Mappo ogni diagnosi del protocollo nel contratto cause del frontend; `da_protocollo`
        # accende il badge "da fonte" (causa-nuovo.html). La probabilita resta "—" (non la inventiamo).
        cause_patrimonio = [
            {"causa": c.get("causa",""), "probabilita": "—", "sensore_conferma": "",
             "patch": c.get("correzione",""), "da_protocollo": c.get("da_protocollo",""),
             "da_sintomo": c.get("sintomo","")}
            for c in cause_trovate if (c.get("causa") or "").strip()
        ]
        # PRECEDENZA ALLA SCIENZA SORGENTATA: se il sintomo nomina un fenomeno che ha
        # causalita_fonte (fonte verificata), lo scegliamo NOI. L'AI non può: la sua lista
        # di fenomeni è fissa a ~15 e taglia fuori i ~30 fenomeni sorgentati (es. kansui per
        # i noodle finiva su "idratazione"). Match sugli alias dichiarati in causalita_fonte.match,
        # preferendo l'alias più lungo (più specifico). Così il lavoro di sorgentazione arriva
        # davvero all'utente nella Causa, "la schermata che vende".
        fen_forzato = None  # (nome, data) del fenomeno sorgentato riconosciuto dal sintomo
        try:
            cur.execute("""SELECT name, data FROM nodes WHERE type IN ('Fenomeno','Tecnica')
                           AND data ? 'causalita_fonte'
                           AND jsonb_typeof(data#>'{causalita_fonte,match}')='array'""")
            _best = None  # (lunghezza_alias, nome, data)
            for _nm, _dt in cur.fetchall():
                _fdd = _dt if isinstance(_dt, dict) else json.loads(_dt)
                for _al in ((_fdd.get("causalita_fonte", {}) or {}).get("match", []) or []):
                    _all = str(_al).lower().strip()
                    if _all and _all in sint_l and (_best is None or len(_all) > _best[0]):
                        _best = (len(_all), _nm, _fdd)
            if _best:
                fen_forzato = (_best[1], _best[2])
        except Exception as _ff_err:
            print(f"[API diagnosi] match fenomeno sorgentato fallito: {_ff_err}", flush=True)
        if key:
            _disc_txt = f"disciplina: {disciplina}" if disciplina else "disciplina: da dedurre dal sintomo"
            _vincolo = (f"IMPORTANTE: il sintomo appartiene alla disciplina '{disciplina}'. Resta RIGOROSAMENTE in "
                        f"questo dominio: cause, fenomeno e correzioni devono essere pertinenti a {disciplina}, "
                        f"NON di altre discipline. Es: un problema di panificazione NON si spiega con la "
                        f"fermentazione del vino/mosto. ") if disciplina else ""
            # se abbiamo già riconosciuto un fenomeno sorgentato, lo FISSIAMO (niente lista): così
            # cause e patch dell'AI sono coerenti con quella scienza, non con un ripiego generico.
            if fen_forzato:
                _fen_schema = (f'"fenomeno":"usa ESATTAMENTE: {fen_forzato[0]} (fenomeno già identificato dal '
                               f'sintomo; non cambiarlo). Genera cause e patch pertinenti a questo fenomeno"')
            else:
                _fen_schema = ('"fenomeno":"scegli ESATTAMENTE uno tra: lievitazione, maglia glutinica, autolisi, '
                               'idratazione, gelatinizzazione, Maillard, crosta, fermentazione, emulsione, coagulazione, '
                               'cristallizzazione, estrazione, montatura, caramellizzazione, ossidazione. Scegli quello '
                               'che è la CAUSA FISICA del difetto descritto, non un processo generico (es. impasto o '
                               'focaccia che si sgonfia in forno = lievitazione o maglia glutinica, NON gelatinizzazione). '
                               'Riporta solo il nome dalla lista"')
            sys=(f"Esperto diagnosi cucina. Sintomo del cuoco: '{sintomo}' ({_disc_txt}). {_vincolo}"
                 f"Cause note dal patrimonio: {cause_ctx}. Genera JSON diagnosi: "
                 f'{{{_fen_schema},"cause":[{{"causa":"...","probabilita":"alta/media/bassa",'
                 f'"sensore_conferma":"come capire al tatto/vista se e questa","patch":"correzione concreta e immediata"}}],'
                 f'"sensori_da_controllare":[{{"sensore":"vista/tatto/olfatto","domanda":"cosa osservare"}}]}}. '
                 f"2-4 cause ordinate per probabilita. Patch concrete come al banco. SOLO JSON.")
            try:
                # Decisione del titolare (29/12 14:40): niente GPT per i testi che l'utente vede. Haiku → Sonnet
                # (ai_gateway.route_fast); se nessuno risponde, restano le cause del patrimonio (sotto).
                # tempo_totale = l'attesa che la pagina Causa dichiara («fino a 40 secondi», ATTESA_MAX_S):
                # due modelli, ma in tutto non oltre i 40 s di prima.
                import ai_gateway as _GWd
                tx = _GWd.route_fast(sys + "\n\nDiagnosi.", max_tokens=700, tempo_totale=40) or ""
                import re as _re
                m=_re.search(r'\{.*\}',tx,_re.DOTALL)
                if m: risultato.update(json.loads(m.group(0)))
            except Exception as _ai_err:
                print(f"[API diagnosi] arricchimento AI fallito: {_ai_err}", flush=True)
        # ONESTA' DEI DATI: fondo patrimonio (da fonte, SEMPRE presente) + AI (proposta), dedup
        # per testo causa. Patrimonio PRIMA. Senza AI (o se fallisce) la Causa non e' mai vuota se
        # il patrimonio ha diagnosi pertinenti. `risultato["cause"]` qui contiene le cause AI (o []).
        cause_ai = risultato.get("cause") if isinstance(risultato.get("cause"), list) else []
        risultato["cause"] = _fondi_cause(cause_patrimonio, cause_ai)
        # LOTTO 13: niente riquadro «Vista — cosa osservare» vuoto (segnaposto dello schema)
        risultato["sensori_da_controllare"] = _togli_segnaposto_sensori(risultato.get("sensori_da_controllare"))
        # Se abbiamo riconosciuto un fenomeno sorgentato dal sintomo, è LUI a comandare: nome
        # coerente + causalita_fonte verificata attaccata direttamente, saltando il lookup per
        # nome (che altrimenti potrebbe ripescare un fenomeno generico come "idratazione").
        if fen_forzato:
            risultato["fenomeno"] = fen_forzato[0]
            _ff = fen_forzato[1]
            if _ff.get("causalita_fonte"):
                risultato["causalita_fonte"] = _ff.get("causalita_fonte")
            if _ff.get("causalita"):
                risultato["causalita_fenomeno"] = _ff.get("causalita")
        # 3. aggancio la causalita del fenomeno (per il tempo Comprensione)
        # ONDATA 3: se il fenomeno ha una causalita SORGENTATA (causalita_fonte: fonte reale
        # citabile + grado), la preferisco e la espongo a parte -> il frontend mostra il "da fonte"
        # VERO (la scienza), non la proposta AI. Ordino per presenza di causalita_fonte, poi causalita.
        fen = (risultato.get("fenomeno","") or "").strip()
        if fen and not fen_forzato:
            fen_key = fen.lower().split()[0] if fen.split() else fen.lower()
            # match per NOME (LIKE) oppure per ALIAS dichiarato (causalita_fonte.match): copre
            # refusi/sinonimi dell'AI (es. "diluzione" senza la i) senza match fuzzy che sbaglia.
            # PRECISIONE: ordino preferendo (1) alias ESATTO, (2) nome che INIZIA con la parola,
            # poi presenza di fonte. Cosi "gelatinizzazione" prende fen-gelatinizzazione e non
            # fen-crosta (il cui nome contiene "gelatinizzazione" come parola secondaria).
            cur.execute("""SELECT data FROM nodes WHERE type IN ('Fenomeno','Tecnica')
                           AND ( LOWER(name) LIKE %s OR (data#>'{causalita_fonte,match}') ? %s )
                           AND (data ? 'causalita' OR data ? 'causalita_fonte')
                           ORDER BY ( (data#>'{causalita_fonte,match}') ? %s ) DESC NULLS LAST,
                                    ( LOWER(name) LIKE %s ) DESC,
                                    ( data ? 'causalita_fonte' ) DESC,
                                    ( data ? 'causalita' ) DESC
                           LIMIT 1""",
                        ("%"+fen_key+"%", fen_key, fen_key, fen_key+"%"))
            fr=cur.fetchone()
            if fr:
                fdd=fr[0] if isinstance(fr[0],dict) else json.loads(fr[0])
                if fdd.get("causalita_fonte"):
                    risultato["causalita_fonte"]=fdd.get("causalita_fonte")
                if fdd.get("causalita"):
                    risultato["causalita_fenomeno"]=fdd.get("causalita")
        # MEMORIA UTENTE (#543): incrocio il fenomeno con lo storico del device
        device = device_id_valido(request.headers.get("X-Device-Id"))
        if device and fen:
            fen_l = fen.lower().split()[0] if fen.split() else fen.lower()
            # trovo gli esperimenti del device i cui protocolli toccano questo fenomeno
            cur.execute("""SELECT eu.parametri, eu.esito, eu.creato, eu.nome
                           FROM esperimenti_utente eu
                           JOIN nodes n ON n.id = eu.protocollo_id
                           WHERE eu.device_id = %s
                           AND n.type='Protocollo'
                           AND EXISTS (
                             SELECT 1 FROM jsonb_array_elements(n.data->'fenomeni') AS f
                             WHERE LOWER(f->>'nome') LIKE %s
                           )
                           ORDER BY eu.creato DESC""", (device, "%"+fen_l+"%"))
            storico = cur.fetchall()
            if storico:
                n_volte = len(storico)
                ultimo = storico[0]
                ultimo_par = ultimo[0] if isinstance(ultimo[0],dict) else (json.loads(ultimo[0]) if ultimo[0] else {})
                ultimo_esito = ultimo[1]
                # costruisco il richiamo (proposto, non imposto - #540)
                par_txt = ""
                if ultimo_par:
                    primo_par = list(ultimo_par.items())[0] if ultimo_par else None
                    if primo_par: par_txt = f" L'ultima volta: {primo_par[0]} {primo_par[1]}."
                richiamo = f"Ci sei gia passato {n_volte} volte su questo.{par_txt}" if n_volte>1 else f"Ci sei gia passato una volta.{par_txt}"
                risultato["memoria_utente"] = {
                    "gia_affrontato": True, "n_volte": n_volte, "ultimo_esito": ultimo_esito,
                    "ultimo_parametro": ultimo_par, "richiamo": richiamo
                }
            else:
                risultato["memoria_utente"] = {"gia_affrontato": False}
        cur.close()
        risultato["fonti_patrimonio"]=len(cause_trovate)
        if contesto_prep:
            risultato["contesto_preparazione"]=contesto_prep
        return jsonify(risultato)
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)})
    finally:
        if conn is not None:
            try: conn.rollback()
            except Exception: pass
            _release_conn(conn)


@bp.route("/v1/composer/simula", methods=["POST"])
def composer_simula():
    """COMPOSER SIMULA (65E, board 5): 'cosa succede se cambio X'. Attraversa la causalita IN AVANTI:
    cambi una variabile -> effetti a catena (timeline) + fenomeni attivati + avvertimenti.
    La materia e' la risposta. Usa la causalita dei fenomeni + la memoria (se c'e' lo storico)."""
    from flask import request, jsonify
    import os, psycopg2, json
    body = request.get_json(silent=True) or {}
    prot_id = body.get("protocollo_id","")
    reagenti = body.get("reagenti",[])
    variabile = (body.get("variabile") or "").strip()
    da_valore = body.get("da_valore","")
    a_valore = body.get("a_valore","")
    if not variabile: return jsonify({"errore":"manca la variabile da cambiare"}), 400
    # Limitatore AI delle pagine pubbliche (come abbina/quiz/supporto), budget "composer:"
    from utils import limite_ai_rotta
    _bloccata = limite_ai_rotta("composer")
    if _bloccata is not None:
        return _bloccata
    key = os.environ.get("ANTHROPIC_API_KEY","")   # simulazione AI: Haiku → Sonnet (mai GPT)
    from db import _get_conn, _release_conn
    conn = None
    try:
        conn = _get_conn(); cur = conn.cursor()
        # contesto: se c'e' un protocollo, prendo i suoi fenomeni + causalita
        fenomeni_ctx = []; nome_prep = ""
        if prot_id:
            cur.execute("SELECT name, data FROM nodes WHERE id=%s AND type='Protocollo'", (prot_id,))
            pr = cur.fetchone()
            if pr:
                nome_prep = pr[0]
                pdd = pr[1] if isinstance(pr[1],dict) else json.loads(pr[1])
                for f in pdd.get("fenomeni",[]):
                    fid = f.get("fenomeno_id")
                    if fid:
                        cur.execute("SELECT data FROM nodes WHERE id=%s", (fid,))
                        fr = cur.fetchone()
                        if fr:
                            fdd = fr[0] if isinstance(fr[0],dict) else json.loads(fr[0])
                            if fdd.get("causalita"):
                                fenomeni_ctx.append({"fenomeno":f.get("nome"),"causalita":fdd.get("causalita")})
        risultato = {"variabile":variabile,"da":da_valore,"a":a_valore,"nome_preparazione":nome_prep,
                     "effetti_timeline":[],"fenomeni_attivati":[],"avvertimenti":[],"profilo_risultante":""}
        if key:
            caus_ctx = json.dumps(fenomeni_ctx[:3],ensure_ascii=False) if fenomeni_ctx else "usa la scienza generale"
            sys=(f"Esperto simulazione culinaria. Preparazione: {nome_prep or 'generica'}. "
                 f"CAMBIO: {variabile} da {da_valore} a {a_valore}. Causalita dei fenomeni: {caus_ctx}. "
                 f"Simula COSA SUCCEDE attraversando la causalita in avanti. JSON: "
                 f'{{"effetti_timeline":[{{"quando":"subito/30min/cottura/finale","effetto":"...","perche":"quale fenomeno"}}],'
                 f'"fenomeni_attivati":["..."],"avvertimenti":["rischi concreti"],'
                 f'"profilo_risultante":"come cambia il risultato finale, concreto"}}. '
                 f"Effetti a catena reali, non generici. SOLO JSON.")
            try:
                # Decisione del titolare (29/12 14:40): niente GPT per i testi che l'utente vede. Haiku → Sonnet
                # (ai_gateway.route_fast); se nessuno risponde, la simulazione resta vuota come prima.
                import ai_gateway as _GWs
                tx = _GWs.route_fast(sys + "\n\nSimula.", max_tokens=700) or ""
                import re as _re
                m=_re.search(r'\{.*\}',tx,_re.DOTALL)
                if m: risultato.update(json.loads(m.group(0)))
            except Exception as _ai_err:
                print(f"[API simula] arricchimento AI fallito: {_ai_err}", flush=True)
        risultato["basato_su_causalita"] = len(fenomeni_ctx)
        cur.close()
        return jsonify(risultato)
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)})
    finally:
        if conn is not None:
            try: conn.rollback()
            except Exception: pass
            _release_conn(conn)


# ═══ QUADERNO 2.0: esperimenti come COMMIT + le 3 memorie (65 board 4, il fossato) ═══
@bp.route("/v1/quaderno/esperimento", methods=["POST"])
def salva_esperimento():
    """Salva un esperimento dell'utente come COMMIT (Git per la cucina). Memoria 1: Esperimento.
    body: {device_id, protocollo_id?, nome, parametri:{...}, risultato, esito(riuscito/rollback/in_corso), note}"""
    from flask import request, jsonify
    import os, psycopg2, json, datetime, uuid
    body = request.get_json(silent=True) or {}
    device = device_id_valido(body.get("device_id")) or device_id_valido(request.headers.get("X-Device-Id"))
    if not device:
        if body.get("device_id") or request.headers.get("X-Device-Id"):
            # dato ma rifiutato (es. il token di sessione): 400, non lo si scrive nel
            # contenitore comune "anon" che chiunque senza device legge
            return jsonify({"errore": "device_id non valido"}), 400
        device = "anon"
    nome = (body.get("nome") or "").strip()
    if not nome: return jsonify({"errore":"manca il nome"}), 400
    from db import _get_conn, _release_conn
    conn = None
    try:
        conn = _get_conn(); cur = conn.cursor()
        # creo la tabella se non esiste
        cur.execute("""CREATE TABLE IF NOT EXISTS esperimenti_utente (
            id TEXT PRIMARY KEY, device_id TEXT, protocollo_id TEXT, nome TEXT,
            parametri JSONB, risultato TEXT, esito TEXT, note TEXT,
            commit_n INTEGER, creato TIMESTAMP DEFAULT NOW())""")
        # numero commit per questo esperimento (stesso nome, stesso device)
        cur.execute("SELECT COALESCE(MAX(commit_n),0)+1 FROM esperimenti_utente WHERE device_id=%s AND nome=%s",(device,nome))
        commit_n = cur.fetchone()[0]
        eid = str(uuid.uuid4())[:12]
        cur.execute("""INSERT INTO esperimenti_utente (id,device_id,protocollo_id,nome,parametri,risultato,esito,note,commit_n)
                       VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
                    (eid, device, body.get("protocollo_id",""), nome, json.dumps(body.get("parametri",{}),ensure_ascii=False),
                     body.get("risultato",""), body.get("esito","in_corso"), body.get("note",""), commit_n))
        conn.commit(); cur.close()
        return jsonify({"id":eid,"nome":nome,"commit_n":commit_n,"salvato":True})
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)})
    finally:
        if conn is not None:
            try: conn.rollback()
            except Exception: pass
            _release_conn(conn)

@bp.route("/v1/quaderno/esperimenti")
def lista_esperimenti():
    """Gli esperimenti dell'utente coi commit (Focaccia 72h #14 [migliorata]...). Memoria 1."""
    from flask import request, jsonify
    import os, psycopg2, json
    device = (device_id_valido(request.args.get("device_id")) or device_id_valido(request.headers.get("X-Device-Id"))
              or "anon")
    try:
        from db import connessione
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("""SELECT id,nome,protocollo_id,parametri,risultato,esito,note,commit_n,creato
                       FROM esperimenti_utente WHERE device_id=%s ORDER BY creato DESC LIMIT 100""",(device,))
            esp=[]
            for r in cur.fetchall():
                esp.append({"id":r[0],"nome":r[1],"protocollo_id":r[2],"parametri":r[3],"risultato":r[4],
                            "esito":r[5],"note":r[6],"commit_n":r[7],"creato":str(r[8])[:16]})
            cur.close()
        return jsonify({"esperimenti":esp,"n":len(esp)})
    except Exception as e:
        return jsonify({"errore":_testo_errore(e),"esperimenti":[]})

@bp.route("/v1/quaderno/maneggiare-la-materia")
def maneggiare_materia():
    """Memoria 2 (Crescita) + Memoria 3 (Materia): come cresci + come reagisce la TUA materia.
    Analizza gli esperimenti dell'utente per fenomeno/materia."""
    from flask import request, jsonify
    import os, psycopg2, json
    from db import connessione
    device = (device_id_valido(request.args.get("device_id")) or device_id_valido(request.headers.get("X-Device-Id"))
              or "anon")
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("SELECT nome,esito,parametri,creato FROM esperimenti_utente WHERE device_id=%s ORDER BY creato",(device,))
            righe = cur.fetchall()
            cur.close()
        if not righe:
            return jsonify({"crescita":[],"nota":"Nessun esperimento ancora. Salva i tuoi esperimenti per costruire la tua memoria."})
        # raggruppo per nome-base, calcolo la crescita (esiti nel tempo)
        from collections import defaultdict
        per_esp = defaultdict(list)
        for nome,esito,par,creato in righe:
            per_esp[nome].append(esito)
        crescita=[]
        for nome,esiti in per_esp.items():
            riusciti = sum(1 for e in esiti if e=="riuscito")
            tot = len(esiti)
            recenti = esiti[-3:]
            crescita.append({"esperimento":nome,"tentativi":tot,"riusciti":riusciti,
                             "stato":"consolidato" if riusciti>=3 and recenti.count("riuscito")>=2 else "in crescita" if riusciti>0 else "primi tentativi"})
        return jsonify({"crescita":crescita,"n_esperimenti":len(per_esp)})
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)})


@bp.route("/v1/fenomeni-madre")
def lista_fenomeni_madre():
    """P2c - ATLANTE nuovo: la lista dei FENOMENI MADRE (solo i veri, is_fenomeno_madre)."""
    from testo_breve import taglia   # principio a fine frase/parola (audit 19/12)
    from flask import jsonify, request
    import os, psycopg2, json
    lang = _lang_valida(request)
    try:
        from db import connessione
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("""SELECT id, name, data FROM nodes WHERE data->>'is_fenomeno_madre'='true' ORDER BY name""")
            madre = []
            for sid, name, data in cur.fetchall():
                dd = data if isinstance(data,dict) else json.loads(data)
                cur.execute("SELECT COUNT(*) FROM edges WHERE to_id=%s AND relation='manifestazione_di'",(sid,))
                n_manif = cur.fetchone()[0]
                # principio tradotto se disponibile (il worker schede scrive i18n[lang].principio)
                pr = dd.get("principio") or ""
                if lang != "it":
                    _tr = (dd.get("i18n") or {}).get(lang)
                    if isinstance(_tr, dict) and isinstance(_tr.get("principio"), str) and _tr["principio"].strip():
                        pr = _tr["principio"]
                madre.append({"slug":sid,"nome":name,"stato":dd.get("stato_editoriale",""),
                              "strati":dd.get("strati",{}),"n_manifestazioni":n_manif,
                              "categoria":dd.get("categoria") or "trasversale",
                              "principio":taglia(pr, 160)})
            cur.close()
        return jsonify({"fenomeni_madre":madre,"n":len(madre)})
    except Exception as e:
        return jsonify({"errore":_testo_errore(e),"fenomeni_madre":[]})

@bp.route("/v1/fenomeno/<slug>/manifestazioni")
def fenomeno_manifestazioni(slug):
    """P2c: le MANIFESTAZIONI di un fenomeno madre + ingredienti collegati."""
    from flask import jsonify
    import os, psycopg2, json
    try:
        from db import connessione
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("""SELECT n.id, n.name, n.data FROM edges e JOIN nodes n ON n.id=e.from_id
                       WHERE e.to_id=%s AND e.relation='manifestazione_di' ORDER BY n.name""",(slug,))
            manif = []
            for mid, mname, mdata in cur.fetchall():
                dd = mdata if isinstance(mdata,dict) else json.loads(mdata)
                manif.append({"slug":mid,"nome":mname,"disciplina":dd.get("categoria",""),
                              "bersaglio":dd.get("numero_bersaglio","")})
            cur.execute("""SELECT DISTINCT n.name FROM edges e JOIN nodes n ON n.id=e.to_id
                       WHERE e.from_id=%s AND e.relation='si_manifesta_in'
                       AND n.type IN ('Ingrediente','Prodotto') LIMIT 12""",(slug,))
            ingredienti = [r[0] for r in cur.fetchall()]
            if not ingredienti:
                cur.execute("""SELECT DISTINCT n.name FROM edges e JOIN nodes n ON n.id=e.from_id
                           WHERE e.to_id=%s AND e.relation IN ('attraversa_fenomeno','si_manifesta_in')
                           AND n.type IN ('Ingrediente','Prodotto') LIMIT 12""",(slug,))
                ingredienti = [r[0] for r in cur.fetchall()]
            cur.close()
        return jsonify({"fenomeno":slug,"manifestazioni":manif,"n_manifestazioni":len(manif),
                        "ingredienti_collegati":ingredienti})
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)})


@bp.route("/v1/chat-multimodale", methods=["POST"])
def chat_multimodale():
    """CHAT MULTIMODALE (il wow al banco): orchestra foto + voce + testo in UNA chiamata.
    Il frontend manda audio e/o foto e/o testo; qui li trasformo (Whisper + Vision) e li unisco in una
    domanda sola, poi rispondo col motore chat ancorato al grafo. Pro per audio/foto.
    multipart/form-data: 'testo'(opz), 'audio'(file opz), 'foto'(1+ file opz), 'contesto'(json opz)."""
    from flask import request, jsonify
    import json
    # Revisione interna #879, secondo giro (P1): corpo controllato dall'intestazione PRIMA di leggerlo; audio e foto
    # letti al massimo fino ai loro tetti; una foto non valida = errore onesto (prima si scartava in silenzio).
    from preparazione_foto import FotoNonValida, MAX_CORPO_PIU_FILE, corpo_troppo_grande, leggi_file_limitato
    from werkzeug.exceptions import HTTPException
    _lang_mm = request.args.get("lang", "it")
    _lang_mm = _lang_mm if _lang_mm in ("it", "en", "es") else "it"
    if corpo_troppo_grande(MAX_CORPO_PIU_FILE):
        return _risposta_foto_non_valida(FotoNonValida("troppo_grande", peso=True), _lang_mm)
    try:
        testo = (request.form.get("testo","") or "").strip()
        contesto_raw = request.form.get("contesto","")
        contesto = json.loads(contesto_raw) if contesto_raw else None
        # gate Pro: audio/foto costano (Whisper+Vision) -> solo abbonati; il testo resta libero
        if ("audio" in request.files) or bool(request.files.getlist("foto")):
            from utils import _e_pro
            _tok = (request.form.get("token") or request.headers.get("X-Token","") or "")   # mai ?token= (R14)
            _uid = _utente_da_token(_tok) if _tok else None
            if not _e_pro(_uid):
                return jsonify({"errore": "solo_pro", "solo_pro": True,
                    "messaggio": "Foto e voce sono funzioni Pro. Abbonati per usarle."}), 402
        pezzi = []
        if testo: pezzi.append(testo)
        import ai_gateway as GW
        # 1. AUDIO -> testo (Whisper)
        if "audio" in request.files:
            af = request.files["audio"]
            audio_mm = af.read(MAX_BYTE_AUDIO + 1)
            if len(audio_mm) > MAX_BYTE_AUDIO:
                return _risposta_audio_troppo_grande()
            try:
                trascr = GW.route_stt(audio_mm, filename=af.filename or "audio.webm", language="it")
                if trascr: pezzi.append(trascr.strip())
            except Exception:
                pass
        # 2. FOTO -> descrizione (Vision), max 4
        foto_files = request.files.getlist("foto")
        n_foto = 0
        descrizioni = []
        for f in foto_files[:4]:
            try:
                prompt_v = ("Elenca in modo conciso gli ingredienti/alimenti o i parametri visibili in questa "
                            "immagine. Se e' un'etichetta, gli ingredienti; se piatto/ingredienti, cosa sono. "
                            "Solo l'elenco, niente commenti.")
                d = GW.route_vision(leggi_file_limitato(f), prompt_v, media_type=f.content_type or "image/jpeg")
                if d: descrizioni.append(d.strip()); n_foto += 1
            except FotoNonValida as fe:
                return _risposta_foto_non_valida(fe, _lang_mm)
            except Exception:
                pass
        if descrizioni:
            pezzi.append("(Dalla foto: " + "; ".join(descrizioni) + ")")
        domanda = " ".join(pezzi).strip()
        if not domanda:
            return jsonify({"errore":"manda almeno testo, audio o foto"}), 400
        # 3. risposta col motore chat ancorato al grafo (route_chat del gateway)
        #    costruisco un prompt che usa il contesto scheda se c'e'
        sys_ctx = ""
        if contesto and isinstance(contesto, dict):
            nome_sch = contesto.get("nome") or contesto.get("slug") or ""
            if nome_sch: sys_ctx = f"L'utente sta guardando: {nome_sch}. "
        prompt = (f"Sei Matter, assistente scientifico del mestiere di cucina/bar. {sys_ctx}"
                  f"Rispondi in modo concreto e operativo, da collega esperto al banco, alla domanda: {domanda}")
        # revisione #877 (P2-7): niente testo finto («(errore nel motore chat)») al posto della risposta e
        # nessuna risposta vuota: l'errore onesto unico della chat, col codice di riferimento
        _esito_mm = {}
        # Decisione del titolare (29/12 14:40): ordine unico della chat, solo Anthropic — modello del piano
        # (Pro → Sonnet, altrimenti Haiku), poi l'altro modello collaudato (in route_chat), mai GPT.
        try:
            from utils import _e_pro as _e_pro_mm
            _tok_mm = (request.form.get("token") or request.headers.get("X-Token", "")
                       or "")   # mai ?token= nell'indirizzo (R14)
            _mod_mm = GW._MODEL_SONNET if (_tok_mm and _e_pro_mm(_utente_da_token(_tok_mm))) else GW._MODEL_HAIKU
        except Exception:
            _mod_mm = GW._MODEL_HAIKU
        try:
            risposta = GW.route_chat(prompt, modello=_mod_mm, esito=_esito_mm)
        except Exception:
            risposta = None
        if GW.testo_senza_contenuto(risposta):
            from routes.chat import messaggio_onesto_senza_risposta
            _d = messaggio_onesto_senza_risposta(_esito_mm, "it", "/v1/chat-multimodale: nessuna risposta AI")
            return jsonify({"errore": _d["codice"], **_d, "domanda_ricostruita": domanda,
                            "foto_lette": n_foto}), 503
        return jsonify({"risposta": risposta, "domanda_ricostruita": domanda, "foto_lette": n_foto})
    except HTTPException:
        # Terzo giro (P2-1 della verifica finale): un corpo chunked oltre MAX_CORPO_PIU_FILE si ferma durante la
        # lettura di request.form/files con 413 (RequestEntityTooLarge): errore dell'UTENTE, va al gestore 413 di
        # app.py (JSON nella lingua, come le altre 5 rotte), non al 500 con registro errori e Sentry.
        raise
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)}), 500


@bp.route("/v1/grafo-ego/<ingrediente>")
def grafo_ego(ingrediente):
    """GRAFO EGO-CENTRICO (il corridoio: SCOPRI). Dato un ingrediente al centro, restituisce 5-8 vicini
    (analogia/contrasto/tradizione) con FORZA del legame + il PERCHE (composti). Ogni vicino e' navigabile
    (tap -> nuovo centro). E' la catena ingrediente -> relazione -> (fenomeno) che rende il grafo il moat."""
    from flask import jsonify, request
    import os, psycopg2, json
    from db import _get_conn, _release_conn
    from routes.criteri import perche_contrasto_nascosto as _perche_nascosto
    conn = None
    try:
        vicini = []
        fenomeni_collegati = []
        conn = _get_conn(); cur = conn.cursor()
        # cerco l'ingrediente: il nodo con PIU archi di abbinamento (il "ricco"), non il nome piu corto.
        # Cosi il grafo-ego e' coerente con scheda/abbina (che gia prendono il nodo ricco). Era il bug
        # basilico: grafo 0 vs scheda 6 (prendeva "basilico" povero invece del gemello con gli archi).
        cur.execute("""SELECT n.id, n.data, COUNT(e.from_id) nc FROM nodes n
                       LEFT JOIN edges e ON e.from_id=n.id AND e.relation='abbinamento_aromatico'
                       WHERE n.type IN ('Ingrediente','Prodotto') AND
                       (LOWER(n.name)=LOWER(%s) OR LOWER(n.name) LIKE LOWER(%s) OR n.id LIKE %s)
                       AND (n.data->>'solo_motore') IS NULL
                       GROUP BY n.id, n.data ORDER BY nc DESC, LENGTH(n.name) LIMIT 1""",
                    (ingrediente, f"%{ingrediente}%", f"ing-{ingrediente.lower()}%"))
        row = cur.fetchone()
        if row:
            ing_id = row[0]
            dd = row[1] if isinstance(row[1], dict) else json.loads(row[1])
            # 1. abbinamenti dai dati del nodo (se presenti)
            for a in (dd.get("abbinamenti") or dd.get("pairings") or [])[:6]:
                if isinstance(a, dict) and (a.get("ingrediente") or a.get("nome")):
                    vicini.append({"nome": a.get("ingrediente") or a.get("nome"), "tipo": "analogia",
                                   "forza": round(a.get("overlap",70)/100.0,2) if a.get("overlap") else 0.7,
                                   "perche": ("" if _perche_nascosto(testo=a.get("perche")) else str(a.get("perche",""))[:100])})
            # 2. vicini dagli ARCHI DI ABBINAMENTO (con overlap vero + perche vero dai composti condivisi)
            if len(vicini) < 5:
                cur.execute("""SELECT n2.name, e.data, e.relation FROM edges e
                               JOIN nodes n2 ON (n2.id=e.to_id OR n2.id=e.from_id)
                               WHERE (e.from_id=%s OR e.to_id=%s) AND n2.type IN ('Ingrediente','Prodotto')
                               AND n2.id<>%s AND (n2.data->>'solo_motore') IS NULL
                               ORDER BY (e.data->>'overlap')::float DESC NULLS LAST LIMIT 10""",
                            (ing_id, ing_id, ing_id))
                for nv, edata, rel in cur.fetchall():
                    if not nv or any(v["nome"]==nv for v in vicini): continue
                    ed = edata if isinstance(edata, dict) else (json.loads(edata) if edata else {})
                    ov = ed.get("overlap") or ed.get("peso")
                    # tipo vero: contrasto se la relazione lo dice, altrimenti analogia
                    tipo = "contrasto" if (rel and "contrast" in str(rel).lower()) else "analogia"
                    perche = ed.get("perche","") or ("condividono composti aromatici" if ov else "collegati nel grafo")
                    # verdetto del revisore 25/12 (#853): i perche' della lista di esclusione non si mostrano
                    if tipo == "contrasto" and _perche_nascosto(ed):
                        perche = "contrasto da verificare al banco"
                    vicini.append({"nome": nv, "tipo": tipo,
                                   "forza": round(ov/100.0,2) if ov else 0.5,
                                   "perche": str(perche)[:100]})
            # 3. fenomeni collegati
            cur.execute("""SELECT DISTINCT n2.id, n2.name FROM edges e
                           JOIN nodes n2 ON (n2.id=e.to_id OR n2.id=e.from_id)
                           WHERE (e.from_id=%s OR e.to_id=%s) AND n2.type='Fenomeno' LIMIT 4""", (ing_id, ing_id))
            for fid, fnome in cur.fetchall():
                fenomeni_collegati.append({"nome": fnome, "slug": fid})
        cur.close()
        # STESSO FILTRO di /v1/abbina (funzione condivisa): scarta auto-varianti, parenti di famiglia,
        # categorie generiche, declassa gli hub. Cosi grafo-ego e abbina sono COERENTI (no parmigiano->formaggi).
        vicini = _pulisci_abbinamenti(vicini, campo="nome", max_famiglia=2, ingrediente_base=ingrediente)
        # famiglia del cercato - match PER PAROLA (manzo trova "maiale stagionato": controllo ogni parola)
        def _fam_di(nome):
            nl = (nome or "").strip().lower()
            if nl in _FAMIGLIA: return _FAMIGLIA[nl]
            for parola, fam in _FAMIGLIA.items():
                if parola in nl: return fam   # "maiale" dentro "maiale stagionato"
            return None
        _fb = _fam_di(ingrediente)
        if _fb:
            # DECLASSA la stessa famiglia (in fondo) invece di toglierla tutta - cosi il grafo non resta vuoto
            stessa = [v for v in vicini if _fam_di(v.get("nome","")) == _fb]
            altri  = [v for v in vicini if _fam_di(v.get("nome","")) != _fb]
            vicini = altri + stessa[:1]  # gli altri prima, al massimo 1 della stessa famiglia in fondo
        return jsonify({
            "centro": ingrediente,
            "vicini": vicini[:8],
            "fenomeni": fenomeni_collegati,
            "nota": "tap su un vicino per esplorarlo; i fenomeni portano alla scienza sotto"
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})
    finally:
        if conn is not None:
            try: conn.rollback()
            except Exception: pass
            _release_conn(conn)


@bp.route("/v1/cambio-conseguenza/<slug>")
def cambio_conseguenza(slug):
    """CAMBIO -> CONSEGUENZA (il motore didattico, contratto epistemico). Data una preparazione o un fenomeno,
    restituisce 'se cambi X -> succede Y' SOLO dai dati VERI (causalita del fenomeno). Non inventa:
    ogni relazione ha lo stato (verificato/supportato) dal peso della causalita. Dove non sa -> 'sperimentale'."""
    from flask import jsonify
    import os, psycopg2, json
    from db import _get_conn, _release_conn
    conn = None
    try:
        conn = _get_conn(); cur = conn.cursor()
        # trovo il nodo (preparazione o fenomeno)
        cur.execute("SELECT id, data FROM nodes WHERE id=%s OR LOWER(name) LIKE LOWER(%s) LIMIT 1", (slug, f"%{slug}%"))
        row = cur.fetchone()
        if not row:
            cur.close()
            return jsonify({"errore": "non trovato"}), 404
        dd = row[1] if isinstance(row[1], dict) else json.loads(row[1])
        relazioni = []
        # raccolgo la causalita: direttamente dal nodo, o dai fenomeni collegati
        caus_sources = []
        if dd.get("causalita"): caus_sources.append(dd["causalita"])
        for f in dd.get("fenomeni", []):
            fid = f.get("fenomeno_id") if isinstance(f, dict) else None
            if fid:
                cur.execute("SELECT data FROM nodes WHERE id=%s", (fid,))
                fr = cur.fetchone()
                if fr:
                    fdd = fr[0] if isinstance(fr[0], dict) else json.loads(fr[0])
                    if fdd.get("causalita"): caus_sources.append(fdd["causalita"])
        # trasformo gli acceleranti/rallentanti in "se cambi X -> Y" con lo stato
        PESO_STATO = {"alto": "verificato", "medio": "supportato", "basso": "supportato"}
        for caus in caus_sources:
            if not isinstance(caus, dict): continue
            for acc in caus.get("acceleranti", [])[:5]:
                if isinstance(acc, dict):
                    dir_txt = "aumenta" if acc.get("direzione")=="su" else "riduce"
                    relazioni.append({
                        "se_cambio": acc.get("fattore",""),
                        "conseguenza": f"{dir_txt} il fenomeno",
                        "forza": acc.get("peso","medio"),
                        "stato": PESO_STATO.get(acc.get("peso","medio"), "supportato")
                    })
            for ral in caus.get("rallentanti", [])[:5]:
                if isinstance(ral, dict):
                    relazioni.append({
                        "se_cambio": ral.get("fattore",""),
                        "conseguenza": "rallenta/ostacola il fenomeno",
                        "forza": ral.get("peso","medio"),
                        "stato": PESO_STATO.get(ral.get("peso","medio"), "supportato")
                    })
        cur.close()
        return jsonify({
            "preparazione": dd.get("nome", slug),
            "relazioni": relazioni,
            "nota": ("queste relazioni vengono dalla scienza del fenomeno (verificate/supportate). "
                     "Per cambi non elencati: provalo e registra nel Quaderno (sperimentale)."),
            "se_vuoto": "nessuna relazione verificata: Matter non inventa. Prova e misura."
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})
    finally:
        if conn is not None:
            try: conn.rollback()
            except Exception: pass
            _release_conn(conn)


@bp.route("/v1/twist", methods=["POST"])
def twist_dal_canone():
    """TWIST dal canone (corridoio ESPLORA). Parti da una preparazione, sostituisci un ingrediente,
    Matter mostra COSA CAMBIA: il profilo prima/dopo + le connessioni del nuovo ingrediente + cosa compensare.
    Usa i dati veri (composer + grafo). Non inventa: dove non sa -> 'provalo e registra'.
    Body: {ingredienti:[...], sostituisci:'gin', con:'mezcal'}"""
    from flask import request, jsonify
    import os, psycopg2, json, urllib.request as ur
    from db import _get_conn, _release_conn
    conn = None
    try:
        body = request.get_json(force=True)
        ingredienti = body.get("ingredienti", [])
        sostituisci = body.get("sostituisci", "")
        con = body.get("con", "")
        if not ingredienti or not sostituisci or not con:
            return jsonify({"errore": "servono: ingredienti[], sostituisci, con"}), 400
        # calcolo profilo DIRETTO dal db (no self-HTTP)
        P = ["dolce","salato","acido","amaro","umami","grasso","corposita","croccante","astringente","piccante","termico","aroma_fresco","aroma_caldo","effervescenza","fermentato","alcolico"]
        conn = _get_conn(); cur = conn.cursor()
        def profilo(ings):
            # MASSIMO per dimensione (dominante+modificatori), coerente col composer/diagnosi (NON la media)
            prof = {k: 0.0 for k in P}
            for s in ings:
                cur.execute("""SELECT data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                               AND (LOWER(name)=LOWER(%s) OR id=%s) ORDER BY (id LIKE 'ing-%%') DESC LIMIT 1""", (s, s))
                r = cur.fetchone()
                if not r: continue
                dd = r[0] if isinstance(r[0], dict) else json.loads(r[0])
                prop = dd.get("proprieta")
                if prop:
                    for k in P:
                        try: prof[k] = max(prof[k], float(prop.get(k, 0)))
                        except Exception: pass
            for k in P: prof[k] = round(prof[k], 1)
            return prof
        prof_prima = profilo(ingredienti)
        nuovi = [con if i.lower()==sostituisci.lower() else i for i in ingredienti]
        prof_dopo = profilo(nuovi)
        cambiamenti = []
        for dim in P:
            v1 = prof_prima.get(dim, 0); v2 = prof_dopo.get(dim, 0)
            if abs(v2 - v1) >= 0.5:
                cambiamenti.append({"dimensione": dim, "prima": v1, "dopo": v2,
                                    "verso": "aumenta" if v2 > v1 else "diminuisce"})
        # connessioni del nuovo ingrediente (query diretta, no self-HTTP)
        connessioni_nuovo = []
        cur.execute("""SELECT id FROM nodes WHERE type='Ingrediente' AND
                       (LOWER(name)=LOWER(%s) OR LOWER(name) LIKE LOWER(%s)) ORDER BY LENGTH(name) LIMIT 1""",
                    (con, f"%{con}%"))
        rr = cur.fetchone()
        if rr:
            cur.execute("""SELECT DISTINCT n2.name FROM edges e JOIN nodes n2 ON (n2.id=e.to_id OR n2.id=e.from_id)
                           WHERE (e.from_id=%s OR e.to_id=%s) AND n2.type='Ingrediente' AND n2.id<>%s LIMIT 5""",
                        (rr[0], rr[0], rr[0]))
            connessioni_nuovo = [x[0] for x in cur.fetchall()]
        cur.close()
        return jsonify({
            "twist": f"{sostituisci} -> {con}",
            "ingredienti_nuovi": nuovi,
            "cosa_cambia": cambiamenti if cambiamenti else [],
            "connessioni_del_nuovo": connessioni_nuovo,
            "nota": ("il profilo mostra cosa cambia davvero (dai composti). " +
                     ("Prova e registra nel Quaderno com'e' venuto." if not cambiamenti else
                      "Guarda cosa aumenta/diminuisce e bilancia se serve.")),
            "stato": "supportato" if cambiamenti else "sperimentale"
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})
    finally:
        if conn is not None:
            try: conn.rollback()
            except Exception: pass
            _release_conn(conn)


@bp.route("/v1/menu/filo", methods=["POST"])
def menu_filo_conduttore():
    """FILO CONDUTTORE del menu (il plus: 10 piatti coerenti). Dato un TEMA e le preparazioni del menu,
    verifica la coerenza col filo e suggerisce cosa aggiungere per mantenerlo. Il filo puo' essere:
    ingrediente / fenomeno / tecnica / territorio(disciplina). Usa dati veri.
    Body: {tema:'pomodoro'|'Maillard'|'cucina napoletana', tipo_filo:'ingrediente'|'fenomeno'|'territorio',
           preparazioni:[id1,id2...]}"""
    from flask import request, jsonify
    import os, psycopg2, json
    from db import _get_conn, _release_conn
    conn = None
    try:
        body = request.get_json(force=True)
        tema = body.get("tema", "").strip()
        tipo_filo = body.get("tipo_filo", "ingrediente")
        preparazioni = body.get("preparazioni", [])
        if not tema:
            return jsonify({"errore": "serve un tema"}), 400
        conn = _get_conn(); cur = conn.cursor()
        coerenti = []; fuori_filo = []
        for pid in preparazioni:
            cur.execute("SELECT name, data FROM nodes WHERE id=%s", (pid,))
            r = cur.fetchone()
            if not r: continue
            nome = r[0]
            dd = r[1] if isinstance(r[1], dict) else json.loads(r[1])
            # verifico se la preparazione e' nel filo
            nel_filo = False
            if tipo_filo == "ingrediente":
                ings = [str(i.get("nome","") if isinstance(i,dict) else i).lower() for i in (dd.get("ingredienti") or dd.get("reagenti") or [])]
                # match su RADICE: "pomodoro" deve trovare "pomodorini", "pomodori", "passata di pomodoro"
                radice = tema.lower().rstrip("aeiuo")[:max(4,len(tema)-2)]
                nel_filo = any(radice in i for i in ings)
            elif tipo_filo == "fenomeno":
                fens = [str(f.get("nome","") if isinstance(f,dict) else f).lower() for f in dd.get("fenomeni",[])]
                nel_filo = any(tema.lower() in f for f in fens)
            elif tipo_filo == "disciplina":
                nel_filo = tema.lower() in str(dd.get("disciplina","")).lower()
            elif tipo_filo == "territorio":
                # il territorio NON e' un dato affidabile sulle ricette (solo ~5% ce l'ha nel nome, e molti
                # sono ambigui). NON lo deduciamo per non inventare. Il filo territorio non e' disponibile.
                nel_filo = False
            (coerenti if nel_filo else fuori_filo).append(nome)
        # suggerimenti: preparazioni col tema negli INGREDIENTI veri (non ILIKE su tutto il JSON = troppo largo)
        suggeriti = []
        if tipo_filo == "ingrediente":
            cur.execute("""SELECT name, data FROM nodes WHERE type='Protocollo' LIMIT 600""")
            for nm, dt in cur.fetchall():
                if nm in coerenti: continue
                ddx = dt if isinstance(dt, dict) else json.loads(dt)
                ings = [str(i.get("nome","") if isinstance(i,dict) else i).lower() for i in (ddx.get("ingredienti") or ddx.get("reagenti") or [])]
                radice = tema.lower().rstrip("aeiuo")[:max(4,len(tema)-2)]
                if any(radice in i for i in ings):
                    suggeriti.append(nm)
                if len(suggeriti) >= 6: break
        elif tipo_filo == "disciplina":
            cur.execute("""SELECT name FROM nodes WHERE type='Protocollo'
                           AND LOWER(data->>'disciplina')=LOWER(%s) LIMIT 6""", (tema,))
            suggeriti = [x[0] for x in cur.fetchall() if x[0] not in coerenti]
        elif tipo_filo == "fenomeno":
            cur.execute("""SELECT name, data FROM nodes WHERE type='Protocollo' LIMIT 600""")
            for nm, dt in cur.fetchall():
                if nm in coerenti: continue
                ddx = dt if isinstance(dt, dict) else json.loads(dt)
                fens = [str(f.get("nome","") if isinstance(f,dict) else f).lower() for f in ddx.get("fenomeni",[])]
                if any(tema.lower() in f for f in fens):
                    suggeriti.append(nm)
                if len(suggeriti) >= 6: break
        elif tipo_filo == "territorio":
            # dato non disponibile: nessun suggerimento inventato
            suggeriti = []
        cur.close()
        return jsonify({
            "tema": tema, "tipo_filo": tipo_filo,
            "coerenti_col_filo": coerenti,
            "fuori_filo": fuori_filo,
            "coerenza": f"{len(coerenti)}/{len(coerenti)+len(fuori_filo)}" if (coerenti or fuori_filo) else "menu vuoto",
            "suggeriti_per_il_filo": suggeriti[:5],
            "territorio_non_disponibile": (tipo_filo == "territorio"),
            "nota": (
                "Il filo per territorio non e' ancora disponibile: la regione dei piatti non e' un dato verificato nel corpus."
                if tipo_filo == "territorio" else
                "Stai costruendo una carta attorno a '" + tema + "'. " +
                ("Tutte le preparazioni sono coerenti col filo." if not fuori_filo else
                 f"{len(fuori_filo)} preparazioni escono dal filo: valuta se tenerle o sostituirle."))
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})
    finally:
        if conn is not None:
            try: conn.rollback()
            except Exception: pass
            _release_conn(conn)


def _costo_litro_preparazione(nome):
    """Se 'nome' e' una preparazione derivata (nodo prep- con resa_ml), calcola il suo EUR/litro
    dal costo reale della ricetta d'origine diviso la resa. Niente prezzo indovinato."""
    n = (nome or "").lower().strip()
    if not n:
        return None
    try:
        from db import carica_grafo
        import json as _j
        db = carica_grafo()
        rr = db.execute("""SELECT data FROM nodes WHERE type='Prodotto'
                           AND LOWER(name) LIKE LOWER(?) AND data->>'tipo_nodo'='preparazione' LIMIT 1""",
                        (f"%{n}%",)).fetchall()
        if not rr:
            return None
        dd = rr[0]["data"] if hasattr(rr[0], "keys") else rr[0][0]
        dd = dd if isinstance(dd, dict) else (_j.loads(dd) if dd else {})
        prep = dd.get("preparazione") or {}
        rid = prep.get("deriva_da_ricetta")
        resa_ml = prep.get("resa_ml")
        if not rid or not resa_ml:
            return None
        rows = db.execute("SELECT ingredienti FROM ricette WHERE id=%s", (rid,)).fetchall()
        if not rows:
            return None
        ingr_raw = rows[0]["ingredienti"] if hasattr(rows[0], "keys") else rows[0][0]
        ingredienti = ingr_raw if isinstance(ingr_raw, list) else (_j.loads(ingr_raw) if ingr_raw else [])
        tot = 0.0
        for i in ingredienti:
            if not isinstance(i, dict):
                continue
            kg = _parse_qta(i.get("quantita", "") or i.get("quantità", ""), i.get("unita", "") or i.get("unità", ""))
            if isinstance(kg, tuple) and kg[0] == "pz":
                nl = (i.get("nome", "")).lower()
                pu = None
                for k, v in _PESO_PEZZO.items():
                    if k in nl or nl in k:
                        pu = v; break
                kg = kg[1] * pu if pu else None
            pk = _prezzo_kg(i.get("nome", ""))
            if kg is not None and pk is not None:
                tot += kg * pk
        if tot <= 0:
            return None
        return round(tot / (float(resa_ml) / 1000.0), 2)
    except Exception:
        return None