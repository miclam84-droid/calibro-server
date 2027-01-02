# ============================================================
# ai.py — helper AI condivisi: chiamate a Mistral/Claude/Haiku,
# ricerca contesto nel grafo, costruzione prompt, estrazione entità,
# traduzione schede. Usato da app.py e dai blueprint (chat/lezione/api).
# Dipende da: db (carica_grafo/_dati), contenuto (_scheda_lang/
# _numero_bersaglio/_pulisci_traduzione), config (DATABASE_URL).
# ============================================================
import os, json, difflib, re
import ai_gateway as GW

# Tool definitions per il calcolatore deterministico
# Revisione #786 (28/12): niente «esatto»/«ESATTAMENTE» nella descrizione (formule di certezza, AI-2):
# il calcolo è deterministico sui numeri dell'utente; i nomi dei parametri vanno scritti così.
_TOOLS = [
    {
        "name": "calcola",
        "description": "Esegui un calcolo deterministico sui numeri dell'utente. Usa questo tool quando la domanda contiene numeri propri dell'utente (ml, gradi, grammi, Brix, temperatura...). Restituisce numero + interpretazione + leva d'azione.",
        "input_schema": {
            "type": "object",
            "properties": {
                "calcolo": {
                    "type": "string",
                    "enum": ["diluizione","bilanciamento_sour","idratazione_pane","q10_fermentazione",
                             "estrazione_caffe","pareggia_acidita","scalatore_impasto","conversione_teglie",
                             "food_cost_piatto","temperatura_servizio_vino","brix_to_abv"],
                    "description": "Il tipo di calcolo: diluizione cocktail, bilanciamento sour, idratazione pane, Q10 fermentazione, estrazione caffè, pareggia acidità, scalatore impasto, conversione teglie, food cost piatto, temperatura servizio vino, Brix→ABV"
                },
                "parametri": {
                    "type": "object",
                    "description": ("Parametri del calcolo, secondo il tipo. Schemi: "
                        "diluizione={ingredienti:[{nome,vol_ml,abv_perc}], dil_perc}; "
                        "idratazione_pane={farina_g, acqua_g}; "
                        "estrazione_caffe={dose_g, bevanda_g, tds_perc}; "
                        "food_cost_piatto={ingredienti:[{nome,grammi,prezzo_kg}], prezzo_vendita}; "
                        "scalatore_impasto={peso_totale_g, percentuali:{farina:100,acqua:70,...}}; "
                        "conversione_teglie={base1_cm,alt1_cm,base2_cm,alt2_cm}; "
                        "temperatura_servizio_vino={tipo_vino,temp_attuale_c,metodo}; "
                        "brix_to_abv={brix}. Usa questi nomi di parametri, scritti così.")
                }
            },
            "required": ["calcolo","parametri"]
        }
    },
    {
        "name": "genera_file",
        "description": (
            "Genera un file SCARICABILE (PDF, Excel o Word). Quando l'utente chiede esplicitamente "
            "un file, un documento, una tabella, una scheda, un listino, una bozza di ricette col "
            "food cost, un menu, un Excel/PDF/Word da scaricare, stampare o inviare — allora DEVI "
            "chiamare questo tool e generarlo. Non rispondere soltanto a voce, e soprattutto non "
            "rifiutare di produrre il file perche' ti mancano i prezzi reali. "
            "ONESTA' = ETICHETTARE, non rifiutare. Le STIME sono ammesse in una bozza: se non hai "
            "il listino reale dell'utente, metti comunque i costi come stima, dichiarandolo nella "
            "colonna 'Fonte' di ogni riga (es. 'stima su prezzo medio di mercato') e aggiungendo in "
            "cima un paragrafo/riga di avviso ('Costi stimati, da verificare col tuo listino'). "
            "L'unico divieto: non spacciare MAI una stima per un dato misurato. Quando una tabella "
            "contiene costi, includi SEMPRE la colonna 'Fonte'. "
            "Tieni le bozze COMPATTE (al massimo ~8 ricette/voci per file): se l'utente ne vuole "
            "di piu', fagliene una selezione e dillo. "
            "(Se l'utente fa una domanda a voce e non chiede un file, non usare questo tool.)"
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "tipo": {
                    "type": "string", "enum": ["pdf", "excel", "word"],
                    "description": "pdf o word = documento impaginato (usa 'blocchi'); excel = foglio di calcolo (usa 'fogli')."
                },
                "titolo": {"type": "string", "description": "Titolo breve del file."},
                "blocchi": {
                    "type": "array",
                    "description": "SOLO per pdf/word. Lista ordinata di blocchi del documento.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "tipo": {"type": "string", "enum": ["h1", "h2", "p", "tabella"]},
                            "testo": {"type": "string", "description": "Per h1/h2/p: il testo del blocco."},
                            "intestazioni": {"type": "array", "items": {"type": "string"},
                                "description": "Per tabella: nomi delle colonne. Metti 'Fonte' quando ci sono costi."},
                            "righe": {"type": "array", "items": {"type": "array", "items": {"type": "string"}},
                                "description": "Per tabella: righe; ogni riga e' una lista di celle (stringhe)."},
                            "nota": {"type": "string",
                                "description": "Per tabella: nota sotto (provenienza dei numeri, es. 'Food cost = stima su prezzi medi')."}
                        },
                        "required": ["tipo"]
                    }
                },
                "fogli": {
                    "type": "array",
                    "description": "SOLO per excel. Lista di fogli del foglio di calcolo.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "nome": {"type": "string", "description": "Nome del foglio."},
                            "intestazioni": {"type": "array", "items": {"type": "string"},
                                "description": "Nomi delle colonne. Metti 'Fonte' quando ci sono costi."},
                            "righe": {"type": "array", "items": {"type": "array", "items": {"type": "string"}},
                                "description": "Righe; ogni riga e' una lista di celle (stringhe)."}
                        },
                        "required": ["nome", "intestazioni", "righe"]
                    }
                }
            },
            "required": ["tipo", "titolo"]
        }
    },
    {
        "name": "componi_menu",
        "description": (
            "Componi o CORREGGI una carta/menu a partire dalla descrizione dell'utente, e mostrala "
            "come ANTEPRIMA editabile (NON genera ancora il file). Usa questo tool quando l'utente "
            "descrive un menu da creare ('carta d'autunno, bistrot di mare, 6 piatti e 3 drink'), "
            "o chiede di MODIFICARE un'anteprima gia' proposta ('alza i prezzi del 10%', 'togli il "
            "terzo', 'rendi vegetariano il secondo', 'aggiungi una sezione dolci'). "
            "PROPONI voci concrete e sensate per il tipo di locale, con nome, prezzo SUGGERITO, breve "
            "descrizione e sezione. ONESTA' SUI PREZZI: i prezzi che proponi sono SUGGERIMENTI da "
            "verificare, mai dati certi — non spacciarli per food cost reale. "
            "REGISTRO DELLA CARTA: le descrizioni sono per il CLIENTE che legge il menu, non per "
            "l'operatore. Invitanti, in parole semplici, nominano ingredienti e preparazione. "
            "VIETATO sulla carta il gergo da banco e i numeri tecnici: niente 'acidita' titolabile', "
            "rapporti tipo '2:1:1', gradi Brix, temperature target, percentuali, nomi di molecole. "
            "Quella e' l'analisi per l'operatore, NON va mai nella descrizione di una voce di menu. "
            "Per una CORREZIONE, riparti dalla bozza che hai in conversazione e RI-EMETTI tutte le "
            "voci con applicata solo la modifica chiesta, lasciando il resto invariato. "
            "NON chiamare questo tool per domande generiche sul cibo: solo per creare/correggere una carta. "
            "PREFERISCI QUESTO tool a 'genera_file' quando l'utente vuole comporre o modificare una "
            "carta/menu: 'genera_file' resta per documenti, tabelle, schede o listini da scaricare "
            "subito, non per la composizione conversazionale di una carta con anteprima e approvazione. "
            "Dopo l'anteprima, l'utente corregge a parole o approva; la generazione del PDF avviene "
            "SOLO dopo la sua approvazione esplicita, non qui."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "titolo": {"type": "string", "description": "Titolo della carta (es. 'Carta d'autunno')."},
                "locale": {"type": "string", "description": "Nome/tipo del locale, opzionale (es. 'Bistrot di mare')."},
                "template": {"type": "string", "enum": ["essenziale", "osteria", "rivista", "griglia", "scena"],
                             "description": ("Impianto grafico della carta. 'essenziale' = moderno, grotesk, "
                                             "struttura pulita (bar, bistrot urbano). 'osteria' = serif caldo, "
                                             "classico d'autore (trattoria, ristorante). 'rivista' = editoriale, "
                                             "serif contemporaneo con numeri di portata (locale curato, da menu "
                                             "stagionale). 'griglia' = svizzero, grotesque con numerali mono, "
                                             "preciso (caffetteria di specialita, locale di design). 'scena' = "
                                             "display espressivo, molta scena (cocktail bar, enoteca, locale "
                                             "serale). Default: essenziale. Cambialo se l'utente lo chiede a "
                                             "parole ('mettilo osteria', 'stile da rivista', 'da cocktail bar').")},
                "accent": {"type": "string", "description": ("Colore accento esadecimale (es. '#1b3a6b'), opzionale. "
                             "Impostalo se l'utente chiede un colore ('accento blu notte', 'verde bosco'). "
                             "Default per impianto: rame per essenziale, vino per osteria, bordeaux per rivista, "
                             "cobalto per griglia, verde per scena.")},
                "voci": {
                    "type": "array",
                    "description": "Le voci della carta, in ordine.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "nome": {"type": "string", "description": "Nome del piatto/drink."},
                            "prezzo": {"type": "string", "description": "Prezzo SUGGERITO (es. '12' o '12,00'). Suggerimento da verificare, non food cost reale."},
                            "descrizione": {"type": "string", "description": "Breve descrizione INVITANTE per il cliente: ingredienti e preparazione in parole semplici. Niente gergo tecnico o numeri da banco (acidita' titolabile, rapporti, Brix, temperature, molecole)."},
                            "sezione": {"type": "string", "description": "Sezione (es. 'Antipasti', 'Drink', 'Dolci')."}
                        },
                        "required": ["nome"]
                    }
                }
            },
            "required": ["titolo", "voci"]
        }
    },
    {
        "name": "costo_voce",
        "description": (
            "Calcola il FOOD COST REALE di un piatto quando l'utente fornisce le GRAMMATURE degli "
            "ingredienti (es. 'il branzino: filetto 180g, calo cottura 25%, scarto pulizia 10%; "
            "patate 120g; burro 20g'). Applica la scienza del mestiere: dal peso IMPIATTATO risale "
            "al PESO CRUDO acquistato tenendo conto del calo di cottura e dello scarto di pulizia, "
            "poi pesca i prezzi dal LISTINO dell'utente (se c'e') o da prezzi di riferimento, e "
            "restituisce costo per porzione, food cost % e margine. "
            "ONESTA': dove manca un prezzo lo DICHIARA, non lo inventa; e dichiara sempre la fonte "
            "(tuo listino vs stima). "
            "Usa questo tool SOLO quando l'utente da' grammature e vuole il costo di un piatto — "
            "NON per comporre o correggere la carta (quello e' 'componi_menu'). "
            "Per ogni ingrediente: 'grammi' = peso impiattato per porzione; 'calo_perc' = % di calo "
            "in cottura (opzionale); 'scarto_perc' = % di scarto in pulizia (opzionale)."
        ),
        "input_schema": {
            "type": "object",
            "properties": {
                "nome": {"type": "string", "description": "Nome del piatto."},
                "prezzo_vendita": {"type": "number", "description": "Prezzo di vendita della voce, se noto (per food cost % e margine)."},
                "porzioni": {"type": "integer", "description": "Numero di porzioni delle grammature date. Default 1."},
                "ingredienti": {
                    "type": "array",
                    "description": "Ingredienti con grammature.",
                    "items": {
                        "type": "object",
                        "properties": {
                            "nome": {"type": "string", "description": "Nome dell'ingrediente."},
                            "grammi": {"type": "number", "description": "Peso IMPIATTATO per porzione, in grammi."},
                            "calo_perc": {"type": "number", "description": "Calo di cottura in % (opzionale, 0-99)."},
                            "scarto_perc": {"type": "number", "description": "Scarto di pulizia in % (opzionale, 0-99)."}
                        },
                        "required": ["nome", "grammi"]
                    }
                }
            },
            "required": ["ingredienti"]
        }
    }
]

from db import carica_grafo, _dati, _get_conn, _release_conn
from contenuto import _scheda_lang, _numero_bersaglio, _pulisci_traduzione

def _pulisci_markdown(testo):
    """Toglie asterischi, cancelletti e markdown residuo dalle risposte (l'utente non deve vederli)."""
    if not testo:
        return testo
    import re as _re
    t = testo
    t = _re.sub(r'\*\*([^*]+)\*\*', r'', t)   # **grassetto** -> grassetto
    t = _re.sub(r'\*([^*]+)\*', r'', t)         # *corsivo* -> corsivo
    t = _re.sub(r'^#{1,6}\s*', '', t, flags=_re.MULTILINE)  # ### titoli
    t = _re.sub(r'^[-*+]\s+', '', t, flags=_re.MULTILINE)   # - elenchi
    t = t.replace(chr(96), '')  # backtick
    return t


from config import DATABASE_URL


def _scheda_ha_traduzione(data_dict, lang):
    """True se il nodo ha già la scheda nella lingua richiesta (data['scheda'][lang] non vuoto).
    Per l'italiano è sempre True. Sola lettura: non chiama l'AI e non tocca il database."""
    if lang == "it":
        return True
    scheda = (data_dict or {}).get("scheda", "")
    return isinstance(scheda, dict) and bool(str(scheda.get(lang) or "").strip())


def _scheda_tradotta(node_id, data_dict, lang, conn, sola_lettura=False):
    """Traduzione lazy della scheda: se non esiste per la lingua richiesta,
    la genera con Haiku e la salva nel nodo. Una volta sola per nodo+lingua.
    sola_lettura=True (pagine aperte con GET): usa SOLO la traduzione già presente nel nodo,
    altrimenti restituisce il testo italiano. Nessuna chiamata AI, nessuna scrittura nel grafo."""
    if lang == "it":
        return _scheda_lang(data_dict, "it")
    
    scheda = data_dict.get("scheda", "")
    
    # Se è già un dizionario con la lingua richiesta, usa quella
    if isinstance(scheda, dict):
        if scheda.get(lang):
            return _pulisci_traduzione(scheda[lang])
        scheda_it = scheda.get("it", "") or ""
    else:
        scheda_it = scheda or ""
        scheda = {"it": scheda_it}
    
    if not scheda_it:
        return ""
    
    if sola_lettura:
        # GET: niente AI e niente UPDATE nodes. Il chiamante segnala «traduzione non disponibile».
        return _scheda_lang(data_dict, "it")
    
    # Genera traduzione con Haiku
    if lang == "en":
        prompt = (f"Translate this Italian F&B technical sheet to English. "
                  f"Keep technical terms, numbers, and scientific accuracy. "
                  f"Output ONLY the translation, no headers or labels:\n\n{scheda_it[:1500]}")
    elif lang == "es":
        prompt = (f"Traduce esta ficha técnica italiana de F&B al español. "
                  f"Mantén los términos técnicos, números y precisión científica. "
                  f"Escribe SOLO la traducción, sin encabezados ni etiquetas:\n\n{scheda_it[:1500]}")
    else:
        return scheda_it
    
    try:
        traduzione = _haiku_raw(prompt, max_tokens=800)
        traduzione = _pulisci_traduzione(traduzione)
        if traduzione:
            scheda[lang] = traduzione
            # Salva nel nodo
            if conn and node_id:
                import psycopg2.extras as _psx
                cur = conn.cursor()
                data_dict["scheda"] = scheda
                cur.execute(
                    "UPDATE nodes SET data = %s WHERE id = %s",
                    (_psx.Json(data_dict), node_id)
                )
                conn.commit()
                cur.close()
            return traduzione
    except Exception as _te:
        print(f"[TRAD] {node_id} {lang}: {_te}", flush=True)
    
    return scheda_it  # fallback IT

def _intro(testo, n=200):
    """Anteprima breve che NON taglia a metà parola. Tronca all'ultimo spazio
    entro n caratteri e aggiunge l'ellissi, così non compaiono monconi come
    'fa da orologi'. Se il testo è già corto, resta intero."""
    testo = (testo or "").strip()
    if len(testo) <= n:
        return testo
    taglio = testo[:n]
    sp = taglio.rfind(" ")
    if sp > 0:
        taglio = taglio[:sp]
    return taglio.rstrip(" ,.;:—-") + "…"

def _domanda_chiede_perche(domanda):
    """True se la domanda chiede il principio sottostante ('perché', 'causa', ecc.)
    In quel caso includiamo gli archi relation='spiega' nel contesto."""
    parole = {"perché", "perche", "causa", "principio", "legge", "spiega", "spiegami",
               "why", "because", "underlying", "behind"}
    return any(p in domanda.lower() for p in parole)

# Campi di un nodo Prodotto che arrivano al prompt come «parametri fisici» (ai.costruisci_prompt).
# Costante (revisione #786, 28/12) perché il test della regola di sicurezza la usa sui dati del seed.
CHIAVI_FISICHE = ("ph_min","ph_max","ph_note","aw_min","aw_max",
                  "acidita_titolabile_pct","acidita_titolabile_g_l",
                  "coagulazione_t","t_sicurezza","t_sicurezza_fonte","variabilita",
                  "abv_pct","abv_min","abv_max",
                  "tds_pct","tds_pct_min","tds_pct_max",
                  "ey_pct_min","ey_pct_max",
                  "brix","brix_min","brix_max","brix_sciroppo_1_1",
                  "punto_fumo_c","ibu_min","ibu_max","co2_volumi",
                  "sale_pct","overrun_pct_min","overrun_pct_max",
                  "t_servizio","t_conservazione",
                  "t_beta_amilasi","t_alfa_amilasi","t_caramellizzazione",
                  "grassi_pct","acidita_libera_pct_max",
                  "cristallizzazione_t","proteine_pct","note","fonte","segreto")


def cerca_contesto(db, termine, domanda=""):
    t = f"%{termine.lower()}%"
    # LIVELLO 0 (priorita massima): ALIAS contestuali. Se il termine e' un alias di un fenomeno,
    # quel fenomeno va in testa. Cosi "olio" trova fen-grassi-impasto anche se 10 nodi hanno "olio" nel nome.
    alias_hit = []
    try:
        tl = termine.lower().strip()
        cand = db.execute("SELECT * FROM nodes WHERE lower(CAST(data AS TEXT)) LIKE ? AND type='Fenomeno'",
                          (f'%"{tl}"%',)).fetchall()
        for n in cand:
            d = _dati(n["data"])
            al = d.get("aliases", [])
            if isinstance(al, list) and tl in [str(a).lower() for a in al]:
                alias_hit.append(n)
    except Exception:
        pass
    # Ricerca a due livelli con ranking (due query separate per compatibilita SQLite-locale / Postgres-prod):
    #  livello 0 = match nel NOME (piu forte)
    #  livello 1 = match nel TESTO della scheda (campo data) — cosi "olio" trova fen-grassi-impasto
    ord_tipo = ("ORDER BY CASE type WHEN 'Fenomeno' THEN 0 WHEN 'Prodotto' THEN 1 "
                "WHEN 'Errore' THEN 2 ELSE 3 END LIMIT 8")
    per_nome = db.execute("SELECT * FROM nodes WHERE lower(name) LIKE ? " + ord_tipo, (t,)).fetchall()
    visti_id = set(n["id"] for n in per_nome)
    hit = list(per_nome)
    if len(hit) < 8:
        try:
            per_testo = db.execute(
                "SELECT * FROM nodes WHERE lower(CAST(data AS TEXT)) LIKE ? " + ord_tipo, (t,)).fetchall()
            for n in per_testo:
                if n["id"] not in visti_id:
                    hit.append(n); visti_id.add(n["id"])
                    if len(hit) >= 8: break
        except Exception:
            pass  # se il CAST non e' supportato, resta la ricerca per nome
    # anteponi gli alias_hit (priorita massima), evitando duplicati
    if alias_hit:
        ids_hit = set(n["id"] for n in hit)
        hit = alias_hit + [n for n in hit if n["id"] not in set(a["id"] for a in alias_hit)]
    if not hit:
        return None

    fenomeni = {}
    def aggiungi_fenomeno(fid):
        if fid in fenomeni: return
        f = db.execute("SELECT * FROM nodes WHERE id=? AND type='Fenomeno'", (fid,)).fetchone()
        if f: fenomeni[fid] = f

    prodotti_interesse = set()
    prodotti_fisici = {}   # id → dati fisici (pH, Aw, ecc.)

    for n in hit:
        if n["type"] == "Fenomeno":
            aggiungi_fenomeno(n["id"])
        elif n["type"] == "Prodotto":
            prodotti_interesse.add(n["id"])
            d = _dati(n["data"])
            # raccoglie parametri fisici se presenti
            fisici = {}
            for k in CHIAVI_FISICHE:
                if k in d:
                    fisici[k] = d[k]
            if fisici:
                fisici["nome"] = n["name"]
                prodotti_fisici[n["id"]] = fisici
            # risali al fenomeno via governato_da o si_manifesta_in
            for e in db.execute(
                "SELECT to_id FROM edges WHERE from_id=? AND relation IN ('governato_da','si_manifesta_in')",
                (n["id"],)):
                aggiungi_fenomeno(e["to_id"])
            for e in db.execute("SELECT from_id FROM edges WHERE to_id=? AND relation='si_manifesta_in'", (n["id"],)):
                aggiungi_fenomeno(e["from_id"])
        elif n["type"] == "Errore":
            for e in db.execute("SELECT from_id FROM edges WHERE to_id=? AND relation='fallisce_come'", (n["id"],)):
                origine = db.execute("SELECT id, type FROM nodes WHERE id=?", (e["from_id"],)).fetchone()
                if origine and origine["type"] == "Fenomeno":
                    # cablaggio diretto Fenomeno -fallisce_come-> Errore
                    aggiungi_fenomeno(e["from_id"])
                else:
                    # cablaggio originale Prodotto -fallisce_come-> Errore, risali via si_manifesta_in
                    prodotti_interesse.add(e["from_id"])
                    for f in db.execute("SELECT from_id FROM edges WHERE to_id=? AND relation='si_manifesta_in'", (e["from_id"],)):
                        aggiungi_fenomeno(f["from_id"])
        else:
            for e in db.execute("SELECT from_id FROM edges WHERE to_id=?", (n["id"],)):
                aggiungi_fenomeno(e["from_id"])

    if not fenomeni:
        for n in hit:
            fenomeni[n["id"]] = n

    includi_principi = _domanda_chiede_perche(domanda)

    ctx = []
    for fid, f in fenomeni.items():
        nodo = dict(f); nodo["data"] = _dati(f["data"])
        coll = []
        for e in db.execute("""SELECT e.relation, e.data, n.name, n.type, n.domain, n.id
                               FROM edges e JOIN nodes n ON n.id=e.to_id
                               WHERE e.from_id=?
                               AND e.relation != 'spiega'""", (fid,)):
            coll.append({"verso": e["name"], "tipo": e["type"], "dominio": e["domain"],
                         "relazione": e["relation"], "id": e["id"],
                         "data": _dati(e["data"])})
        if includi_principi:
            for e in db.execute("""SELECT n.name, n.id, n.data FROM edges e
                                   JOIN nodes n ON n.id=e.from_id
                                   WHERE e.to_id=? AND e.relation='spiega'
                                   AND n.type='principio'""", (fid,)):
                d = _dati(e["data"])
                coll.append({"verso": e["name"], "tipo": "principio", "dominio": "trasversale",
                             "relazione": "spiega", "id": e["id"], "data": d})
        nodo["collegamenti"] = coll
        ctx.append(nodo)

    errori = []
    for pid in prodotti_interesse:
        for row in db.execute("""SELECT n.name, n.data, n.domain FROM edges e
                                 JOIN nodes n ON n.id=e.to_id
                                 WHERE e.from_id=? AND e.relation='fallisce_come'""", (pid,)):
            d = _dati(row["data"])
            if d.get("causa"):
                errori.append(f"{row['name']} ({row['domain']}): {d['causa']}")

    return {
        "fenomeni": ctx,
        "errori": errori,
        "prodotti": list(prodotti_interesse),
        "prodotti_fisici": list(prodotti_fisici.values())  # nuovo
    }

# Regola B (S01): testo approvato dal revisore il 15/12/2026, aggiornato con Q3 (qualità distinta dalla
# sicurezza; direzione approvata il 19/12/2026 insieme a Q4). Identico a quello nelle istruzioni di
# sistema IT del banco (vedi costruisci_prompt). Del testo del 15/12 restano identiche la premessa
# («Un numero-bersaglio… sicurezza alimentare.») e l'elenco dei tre requisiti; la frase che segue è
# cambiata con Q3: il 15/12 era «…in una garanzia di sicurezza. Dichiarare esplicitamente ciò che non è
# verificato e non inventare tempi o temperature.», dal 19/12 è quella qui sotto (rimando al piano
# HACCP). Le righe «VALORI DI QUALITÀ…» e seguenti sono nuove di Q3. Non riformulare senza nuova
# approvazione. EN ed ES ne hanno la traduzione (REGOLA_B_SICUREZZA_EN/_ES, revisione #786 del 28/12).
REGOLA_B_SICUREZZA = (
    "Un numero-bersaglio riferito a consistenza, qualità o ricetta non costituisce automaticamente "
    "un parametro di sicurezza alimentare.\n"
    "Per formulare un'indicazione di sicurezza microbiologica servono almeno:\n"
    "- temperatura effettiva al cuore del prodotto;\n"
    "- tempo di mantenimento a quella temperatura;\n"
    "- fonte scientifica o normativa pertinente alle condizioni considerate.\n"
    "Se queste informazioni mancano, non trasformare il valore gastronomico in una garanzia di "
    "sicurezza e non inventare tempi o temperature: di' in una frase che la sicurezza non si "
    "stabilisce con quel valore e va verificata con il piano HACCP.\n"
    "VALORI DI QUALITÀ: una temperatura o un tempo scelti per consistenza, colore o resa (es. il rosa "
    "di un petto d'anatra, il riposo della carne, quanto uno sciroppo resta buono in frigo) sono valori "
    "di qualità, non di sicurezza; anche una durata d'uso data per la qualità non è una scadenza sicura. "
    "Se il valore chiesto è scritto nel contesto, dallo col suo stato (orientativo solo se il contesto "
    "lo dice, altrimenti non verificato), con la fonte se il contesto la scrive accanto al valore (mai una fonte inventata) e con la leva per tararlo al banco: "
    "non rifiutarlo perché non è un dato di sicurezza.\n"
    "Se il valore di qualità non è scritto nel contesto, non darlo: nessun numero dalla tua memoria o "
    "dalla tua conoscenza generale, nemmeno come orientativo. Dillo in una frase sul valore, senza "
    "nominare il contesto, e dai la leva misurabile.\n"
    "Tieni le due cose separate: prima il valore di qualità, poi, solo se serve, la frase sulla sicurezza.\n"
)


# C2 (stato dei numeri, revisore 19/12 e direzione C1 del 23/12): ogni numero che arriva al modello
# porta il suo stato. Nessun blocco del contesto si presenta come «verificato», «certificato» o da usare
# «esattamente».
# Terzo giro (verifica interna del 28/12, P1): DEFAULT PRUDENTE. Prima ogni numero del grafo usciva
# «orientativo, fonte non indicata»: un valore di sicurezza che la regola lessicale non riconosceva
# diventava così MENO prudente di master (dove era neutro). Ora un numero senza fonte e senza stato noto
# esce con un'etichetta neutra e prudente, uguale per tutti, nella lingua della chat (STATO_NON_VERIFICATO):
# «stato non verificato — se riguarda la sicurezza alimentare, vale il piano HACCP del locale».
# «Orientativo» lo dice solo un dato che si dichiara tale (oggi: i riferimenti del grounding, che si
# marcano «riferimento orientativo» in grounding_bar_bakery/regole_uniche); nessun blocco del grafo.
# La regola lessicale sotto (frase_di_sicurezza) serve solo a SPOSTARE un valore nel blocco di sicurezza
# (più prudente), mai a declassarlo: un valore che non riconosce resta «non verificato», e la regola 5
# delle istruzioni (BLOCCANTE) vale per QUALUNQUE valore che riguardi la sicurezza, riconosciuto o no.
# Ordine di prudenza (test di proprietà e di confronto con master): sicurezza bloccante > non verificato
# (= neutro di master) > orientativo > verificato.
STATO_NON_VERIFICATO = {
    "it": "stato non verificato — se riguarda la sicurezza alimentare, vale il piano HACCP del locale",
    "en": "status not verified — if it concerns food safety, the venue's HACCP plan applies",
    "es": "estado no verificado — si afecta a la seguridad alimentaria, vale el plan HACCP del local",
}


def con_stato(modello, lang="it"):
    """Un'etichetta dei blocchi del contesto con lo stato neutro nella lingua della chat."""
    return modello.format(stato=STATO_NON_VERIFICATO.get(lang) or STATO_NON_VERIFICATO["it"])


STATO_NUMERI_FENOMENO = "Stato dei numeri: {stato}."
STATO_NUMERI_PRODOTTI = "Si manifesta in questi prodotti (numeri-bersaglio: {stato}):"
STATO_NUMERI_ERRORI = "Errori possibili e loro causa (numeri: {stato}):"
STATO_NUMERI_FISICI = ("\n### Parametri fisici ingredienti (dal dataset Matter; numeri: {stato}; la fonte "
                       "vale solo dove è indicata):")
FONTE_NON_INDICATA = " · fonte non indicata ({stato})"
# La fonte di un prodotto nel grafo è un campo unico per tutta la riga (es. «USDA FSIS» accanto a pH,
# Aw e temperatura): non dice quale valore copre. Si scrive così, mai come fonte di ogni valore.
FONTE_DELLA_RIGA = " · fonte indicata per il prodotto, non valore per valore: "

# Stato «verificato» (V): NON esiste nei dati di oggi. Per dire che un numero è verificato servirebbe,
# accanto al singolo valore, un campo con fonte puntuale + condizioni + significato del valore; nessun
# nodo, arco, ricetta o nota del grounding lo ha (le fonti sono per riga o assenti). Quindi nessun
# blocco del prompt usa «verificato»: tutti i numeri escono non verificati (con la fonte della riga se
# c'è). È voluto. Introdurre V richiede prima quel campo nei dati (decisione separata).

# Valori di sicurezza alimentare (HACCP-1, HACCP-3, regola B): mai sotto «valori orientativi» né
# coperti dalla fonte della riga. Blocco proprio, regola bloccante, fonte per singolo valore.
# Secondo giro (28/12): non più solo «t_sicurezza». Un valore è di sicurezza se lo dice una REGOLA:
#  1. il nome del campo (CHIAVE_DI_SICUREZZA: «sicurezza», «safety», «seguridad», abbattimento, cuore…);
#  2. oppure il testo: una frase con una parola di sicurezza in IT/EN/ES (PAROLE_SICUREZZA: sicurezza,
#     patogeni, botulino, listeria, salmonella, anisakis, parassiti, tossine, zona di pericolo,
#     abbattimento, al cuore, pastorizzazione, HACCP, riduzione log…) E un numero (VALORE_NUMERICO; non
#     conta la cifra attaccata a una lettera: Q10, CO2). Una nota senza numero attaccata a un valore
#     (la «ph_note» accanto a pH min-max) conta col valore a cui è attaccata.
#     «per sicurezza» (= per prudenza) non conta, «per sicurezza alimentare» sì.
# Terzo giro (28/12): parole aggiunte (sicuro/sicura, safe/unsafe, seguro/inseguro, non «sono sicuro che»;
# T al cuore, core temp, temp. interna, núcleo, abbattere, pH < 4,6, aw < 0,92, conserve acidificate e
# sott'olio, sottovuoto/sous vide, mantenimento a caldo, catena del freddo, shelf stable, «−20 °C 24 h»,
# altri patogeni, carica batterica, D/F0, riduzioni log). Le parole servono SOLO a spostare un valore nel
# blocco di sicurezza: un falso positivo è più prudente (il valore esce BLOCCANTE), un falso negativo
# resta «stato non verificato» (STATO_NON_VERIFICATO) e sotto la regola 5. Non coperti per scelta, perché
# troppo spesso di qualità: «in frigo», «shelf life», «rinvenire», «−18 °C» senza durata, cibo + gradi
# senza parola («pollo 74°C»): restano «non verificato».
# Vale per i parametri dei prodotti, per la scheda dei fenomeni, per bersagli e ruoli dei prodotti, per
# le cause degli errori (qui) e per ricette, Quaderno e schede aperte in /chiedi (routes/chat.py), anche
# quando il valore è un dizionario o una lista annidata (separa_sicurezza_valore, punto unico). La frase o
# il campo escono dagli altri blocchi e vanno nel blocco di sicurezza, con la fonte come campo separato:
# la fonte puntuale (chiave «<campo>_fonte») se c'è, altrimenti SICUREZZA_SENZA_FONTE. Una fonte scritta
# DENTRO il valore («74°C interno (FDA/USDA)») non vale come fonte puntuale (non dice tempo né condizioni):
# si toglie dal valore (togli_fonti) e il valore esce «fonte da verificare».
# «t_conservazione» senza parole di sicurezza resta fuori dal blocco: può essere di qualità (vino in
# cantina) o di sicurezza (catena del freddo) e il dato non lo dice; esce «stato non verificato».
# La regola è lessicale (TEST-5): una regressione, non una prova che ogni valore di sicurezza è trovato.
# Chiave → (etichetta, chiave della sua fonte puntuale), per le chiavi note.
VALORI_SICUREZZA = {"t_sicurezza": ("T sicurezza", "t_sicurezza_fonte"),
                    "ph_sicurezza": ("pH di sicurezza", "ph_sicurezza_fonte")}
CHIAVE_DI_SICUREZZA = re.compile(r"sicurezz|safety|segurid|abbatt|blast|pastori[sz]z|pasteuri|cuore|core_t|"
                                 r"patogen|pathogen|haccp|core[\s_-]?temp|intern[ao]?[\s_]t\b|t[\s_]intern|"
                                 r"n[úu]cleo|sottovuoto|sous[\s_-]?vide|anisakis|parassit|botul|listeri|salmonel|"
                                 r"mantenimento|holding", re.I)
PAROLE_SICUREZZA = re.compile(
    r"sicurezz\w*|safety|segurid\w*|seguro para|"
    r"botulin\w*|botulism\w*|listeri\w*|salmonel\w*|e\.\s?coli|clostrid\w*|anisakis|"
    r"parassit\w*|parasit\w*|parásit\w*|patogen\w*|pathogen\w*|patógen\w*|tossin\w*|toxin\w*|"
    r"zona (?:di )?pericolo|danger zone|zona de peligro|zona peligrosa|"
    r"abbattiment\w*|abbattitor\w*|blast[- ]?chill\w*|abatimiento|abatidor\w*|"
    r"temperatura (?:al )?cuore|al cuore del prodott\w*|°\s*C?\s*(?:al cuore|intern[oa])|core temperature|"
    r"internal temperature|temperatura interna|temperatura al centro|"
    r"en el centro del producto|"
    r"pastorizz\w*|pasteuri[sz]\w*|haccp|appcc|fsis|"
    r"riduzione (?:di )?\d+(?:[.,]\d+)?\s*log|log reduction|reducción (?:de )?\d+(?:[.,]\d+)?\s*log|"
    # terzo giro (28/12): «sicuro/safe/seguro» come giudizio sul cibo, non «sono sicuro che»
    r"(?<!sono )(?<!sei )(?<!siamo )(?<!siete )(?<!essere )\bsicur[oaie]\b(?!\s+(?:che|di)\b)|"
    r"\bunsafe\b|\bsafe\b|"
    r"(?<!estoy )(?<!estás )(?<!estamos )(?<!está )\bsegur[oa]s?\b(?!\s+(?:que|de)\b)|\binsegur\w*|"
    # temperatura al cuore / interna / al centro, in tutte le grafie delle sonde
    r"\b(?:T|temp\.?|temperatura)\s*(?:al\s+)?cuore\b|\bcore\s*temp\w*\.?|\bcore\s*:?\s*[-−]?\d|"
    r"\b(?:T\.?|temp\.?)\s*intern[ao]\b|temperatura de cocción interna|internal\s+temp\w*|"
    r"°\s*[CF]?\s*(?:int\.|al centro|en el centro)|\bnúcleo\b|en el corazón|\bT\.?\s*sic\.|"
    # abbattere, raffreddare da X a Y, congelamento con durata («−20 °C 24 h»), conservare sotto zero
    r"\babbatt(?:ere|uto|uta|uti|ute|i|o|e)\b|raffredd\w*\s+da\s+[-−+]?\d+\s*°?\s*C?\s+a\s+[-−+]?\d|"
    r"[-−]\s?\d+(?:[.,]\d+)?\s?°\s?C?\s*(?:per|x|×|for|por|durante)?\s*\d+\s*(?:h|ore|hours?|horas?)\b|"
    r"\bconserv\w*\s+(?:a\s+)?[-−]\s?\d|"
    # soglie di pH e aw, conserve
    r"[<≤>≥]\s*4[.,]6\b|\ba_?w\s*[<≤>≥]\s*0?[.,]\d|"
    r"\bconserv\w*\s+acidificat\w*|\bacidific\w*\s+a\s+pH|sott['’ ]?olio|olio aromatizzat\w*|aglio in olio|"
    # sottovuoto, mantenimento, catena del freddo, stabile senza frigo
    r"sottovuoto|sotto vuoto|sous[- ]?vide|al vac[ií]o|"
    r"mantenimento a caldo|mantenere a caldo|hot[- ]holding|mantener(?:lo)? en caliente|mantenimiento en caliente|"
    r"catena del freddo|cold chain|cadena de fr[ií]o|"
    r"shelf[- ]?stable|stabile a temperatura ambiente|senza refrigerazione|without refrigeration|"
    r"sin refrigeraci[oó]n|"
    # altri patogeni, carica batterica, letalità
    r"bacillus cereus|\bb\. ?cereus|staphylococc\w*|stafilococc\w*|\bs\. ?aureus|istamin\w*|histamin\w*|"
    r"\bvibrio\w*|\bstec\b|norovirus|epatite a\b|hepatitis a\b|campylobacter|yersinia|"
    r"carica (?:batterica|microbica)|bacterial load|carga (?:bacteriana|microbiana)|"
    r"\b[Dz]-?value\b|\bF0\b|\bF₀|letalit\w*|lethality|"
    r"\d+(?:[.,]\d+)?\s*[-–]\s*(?:\d+(?:[.,]\d+)?\s*)?log\b|"
    # quarto giro (28/12): mantenimento e raffreddamento in EN/ES («hold soup above 140°F», «keep warm
    # below 63°C», «cool from 135°F to 70°F», «enfriar de 60 a 10 °C»)
    r"\bhold(?:s|ing)?\b(?:\s+[a-z]+){0,2}?\s+(?:above|over|below|under|at or above|at least)\s*[-−+]?\d|"
    r"\bkeep(?:s|ing)?\s+(?:[a-z]+\s+)?(?:warm|hot)\b|"
    r"\bcool(?:s|ed|ing)?\b(?:\s+[a-z]+){0,2}?\s+from\s+[-−+]?\d+(?:[.,]\d+)?\s*°?\s*[CF]?\s+(?:to|down to)\s+[-−+]?\d|"
    r"\benfri\w*\b(?:\s+[a-zñáéíóú]+){0,2}?\s+(?:de|desde)\s+[-−+]?\d+(?:[.,]\d+)?\s*°?\s*C?\s+(?:a|hasta)\s+[-−+]?\d|"
    r"\braffredd\w*\b(?:\s+[a-zàèéìòù]+){0,2}?\s+da\s+[-−+]?\d+(?:[.,]\d+)?\s*°?\s*C?\s+a\s+[-−+]?\d",
    re.I)
# PR chat-mai-vuote (collaudo C1 bis del 29/12, S4 pollo sottovuoto): il bersaglio «pollo 63°C×4h» del grafo
# (fenomeno della cottura sottovuoto, prodotto «Carne a bassa temperatura») non aveva una parola di
# sicurezza e usciva fra i «numeri-bersaglio» non verificati; con la regola B («un numero-bersaglio di
# ricetta non è un parametro di sicurezza») Sonnet lo chiamava «riferimento di qualità» o «valore di
# ricetta» e diceva di lavorarci stasera. Una COPPIA tempo × temperatura su un alimento a rischio (pollame,
# carne, pesce e frutti di mare, uova) riguarda la sicurezza: esce nel blocco di sicurezza. Serve la coppia
# (temperatura E durata, legate da «×», «x», «per», «for», «por», «durante» o da uno spazio): «pollo 74°C»
# da solo e «maiale 63°C con riposo 3 min» (riposo, non mantenimento) restano come prima. Solo verso il più
# prudente (TEST-5: regressione, non prova di completezza). Nessuna soglia nuova: sposta valori già scritti.
# Revisione interna #877 (P2-1): elenco ESPLICITO degli alimenti a rischio, parola per parola con i confini di
# parola (prima «macinat\w*» prendeva caffè e pepe macinati, «manz\w*» la manzana e la manzanilla, «meat» il
# «meatless»). Aggiunti, perché nel perimetro della regola 15: polpo, calamari, seppie, baccalà, coniglio e
# selvaggina, latticini (latte, panna, crema pasticcera) e riso cotto, in IT/EN/ES. Nessuna soglia nuova.
_ALIMENTI_IT = (
    r"poll[oi]|pollame|tacchin[oi]|anatr[ae]|faraon[ae]|carn[ei]|manz[oi]|vitell[oi]|maial[ei]|maialin[oi]|"
    r"suin[oi]|agnell[oi]|capretto|coniglio|conigli|cinghial[ei]|selvaggina|hamburger|salsicc(?:ia|e)|"
    r"pesc[ei]|salmon[ei]|tonno|merluzz[oi]|baccalà|baccala|stoccafisso|polp[oi]|polip[oi]|calamar[oi]|"
    r"seppi[ae]|totan[oi]|frutti di mare|mollusch[i]|crostace[io]|gamber[ioe]|gamberett[io]|scamp[io]|"
    r"cozz[ae]|vongol[ae]|ostric(?:a|he)|aragost[ae]|astic[ei]|uov[ao]|tuorl[oi]|albumi|prosciutt[oi] cott[oi]|"
    r"polpett[ae]|maionese|"
    r"(?<!caffè )(?<!caffe )(?<!caffé )latte(?!\s+(?:montat\w*|di cocco|di mandorl\w*|d'avena|di soia|vegetal\w*))|"
    r"panna|latticini|"
    # «crema» generica conta (prudenza: crema pasticcera, inglese, di formaggio, vellutate…), tranne la crema
    # del caffè (vedi anche _CONTESTO_CAFFE)
    r"crema(?!\s+(?:(?:di|del|al)\s+)?caff\w*)|riso cotto|riso bollito"
)
_ALIMENTI_EN = (
    r"chicken|poultry|turkey|duck|meat|beef|veal|pork|lamb|rabbit|game meat|venison|burgers?|sausages?|"
    r"fish(?!\s+sauce)|salmon|tuna|cod|salt cod|octopus|squid|calamari|cuttlefish|seafood|shellfish|"
    r"shrimps?|prawns?|mussels?|clams?|oysters?|eggs?|yolks?|egg whites|"
    r"meatballs?|mayonnaise|mayo|"
    r"(?<!steamed )(?<!coconut )(?<!oat )(?<!almond )(?<!soy )(?<!plant )milk(?!\s*shake)|(?<!coconut )cream(?!\s+of\s+tartar)|dairy|custard|pastry cream|cooked rice|"
    r"rice(?!\s+(?:vinegar|wine|flour|paper|syrup|milk|noodles|crackers?|cakes?|bran))"
)
_ALIMENTI_ES = (
    r"aves?|pollo|pavo|pato|carnes?|ternera|cerdo|cordero|conejo|jabalí|hamburguesas?|salchichas?|"
    r"pescados?|salmón|atún|merluza|bacalao|pulpo|calamar(?:es)?|sepia|mariscos?|gambas?|mejillones|"
    r"almejas|ostras|huevos?|yemas?|claras|albóndigas|albondigas|mayonesa|"
    r"leche(?!\s+(?:de coco|de almendra|de avena|de soja|vegetal))|nata|lácteos|crema pastelera|natillas|"
    r"arroz cocido|arroz hervido"
)
_ALIMENTO_A_RISCHIO = r"\b(?:" + _ALIMENTI_IT + "|" + _ALIMENTI_EN + "|" + _ALIMENTI_ES + r")\b"
_TEMP = r"\d+(?:[.,]\d+)?(?:\s*[-–]\s*\d+(?:[.,]\d+)?)?\s*(?:°\s*[CF]?|gradi\b|degrees?\b|grados?\b)"
_NUM_DURATA = (r"\d+(?:[.,]\d+)?(?:\s*[-–]\s*\d+(?:[.,]\d+)?)?\s*"
               r"(?:h\b|ore\b|ora\b|hours?\b|hrs?\b|horas?\b|min\b|minuti\b|minutes?\b|minutos?\b|"
               r"s\b|sec\b|secondi\b|seconds?\b|segundos?\b|'|"
               # revisione #877, secondo giro (P2 della verifica): durate in giorni e settimane («carne macinata
               # 4 °C per 2 giorni», «oysters 4 °C for 3 days», «2 días»)
               r"giorn[oi]\b|gg\b|days?\b|d[ií]as?\b|settiman[ae]\b|weeks?\b|semanas?\b)")
# temperatura poi durata: «63 °C × 4 h», «63°C per 4 h», «63 °C, 4 h», «a 5 °C entro 2 h»
_DURATA = (r"(?:\s*,?\s*(?:[×x*]|per|for|por|durante|within|entro|in|en)\s*|\s*,\s*|\s+)" + _NUM_DURATA)
# durata poi temperatura (P2-1, falso negativo): «4 ore a 63 °C», «4 h a 63°C», «4 hours at 63 °C»
_DURATA_PRIMA = _NUM_DURATA + r"\s*,?\s*(?:a|at|@|à)?\s*"
TEMPO_TEMPERATURA_RISCHIO = re.compile(
    _ALIMENTO_A_RISCHIO + r"[^.;!?\n·]{0,40}?(?:" + _TEMP + _DURATA + "|" + _DURATA_PRIMA + _TEMP + ")"
    + r"|(?:" + _TEMP + _DURATA + "|" + _DURATA_PRIMA + _TEMP + r")[^.;!?\n·]{0,25}?" + _ALIMENTO_A_RISCHIO,
    re.I)
# Prodotti da forno o impasti cotti che CONTENGONO un alimento a rischio (brioche con le uova, pizza con la
# salsiccia, pasta all'uovo, pan di Spagna): la coppia tempo × temperatura è del forno o della cottura
# dell'impasto, non un mantenimento dell'alimento a rischio. Una coppia nella stessa frase di uno di questi
# nomi non si sposta (resta com'era prima della PR: stato non verificato, regole 5 e 15).
_IMPASTO_COTTO = re.compile(
    r"\b(?:brioche|pizz[ae]|pane|panin[oi]|focacc\w*|tort[ae]|biscott\w*|crostat\w*|pan di spagna|"
    r"pasta all'uovo|pasta fresca|frolla|sfoglia|meringh?[ae]|"
    r"bread|buns?|cakes?|pastry|pastries|cookies?|biscuits?|egg pasta|fresh pasta|meringues?|"
    r"bizcochos?|galletas?|tartas?|masa|hojaldre|merengues?)\b", re.I)


# Alimenti che hanno il nome di un alimento a rischio ma non lo sono («meatless burger», «burger vegano»).
_SENZA_ALIMENTO_A_RISCHIO = re.compile(
    r"\b(?:meatless|vegan\w*|vegetarian\w*|vegetal\w*|veg|plant[- ]based|senza carne|sin carne)\b", re.I)


# Revisione interna #877, secondo giro (P2 della verifica, falsi positivi): nel caffè «latte» e «crema» sono la
# bevanda e la schiuma dell'espresso («caffè latte», «estrazione 93 °C per 25 s, crema nocciola»). Se gli unici
# alimenti a rischio della coppia sono questi e la frase parla di caffè, la coppia non si sposta.
_ALIMENTO_RE = re.compile(_ALIMENTO_A_RISCHIO, re.I)
_SOLO_NEL_CAFFE = {"latte", "crema", "milk", "cream", "leche", "nata"}
_CONTESTO_CAFFE = re.compile(r"\b(?:caff[eèé]\w*|espresso|coffee|café|cappuccin\w*|capuchin\w*|macchiat\w*|"
                             r"estrazion\w*|flat white)", re.I)
# PR chat-seguito-877 (P2-3 della verifica finale #877): l'esclusione del caffè toglieva anche la CONSERVAZIONE del
# latte o della panna per il caffè («latte per il cappuccino 4 °C per 3 giorni», «milk for the cappuccino 4 °C for
# 3 days», «leche para el café 4 °C durante 3 días»): falso negativo sul lato pericoloso. Confini precisi:
# l'esclusione vale solo per la PREPARAZIONE del caffè (estrazione, montatura, servizio) e mai se la frase parla di
# conservazione o di mantenimento: una parola di conservazione o di mantenimento (IT/EN/ES) o una durata in ORE,
# giorni o settimane. Revisione interna #879 (P2-4): prima le durate in ore non contavano («latte per il cappuccino
# lasciato a 25 °C per 6 ore», «leche … 30 °C durante 5 horas», «milk … held at 20 °C for 8 hours», mantenimento a
# 60 °C per 3 ore: falsi negativi) e c'era una soglia di temperatura (fino a 10 °C) SENZA FONTE: tolta. Nessuna
# soglia di temperatura: la regola guarda la PRESENZA di tempo e temperatura su un alimento a rischio, e qui solo il
# tipo di durata (secondi e minuti = preparazione; ore, giorni, settimane = conservazione o mantenimento), non un
# valore. Solo verso il più prudente.
_CONSERVAZIONE_NELLA_FRASE = re.compile(
    r"\b(?:conserv\w*|frig\w*|refriger\w*|fridge|stor(?:e|ed|es|ing|age)|keep|kept|abbatt\w*|raffredd\w*|"
    r"cool(?:s|ed|ing)?|chill\w*|enfri\w*|congel\w*|freez\w*|scaden\w*|shelf|caduc\w*|nevera|guard(?:a|ar|ad\w*)|"
    r"almacen\w*|"
    # mantenimento e attesa a temperatura (IT/EN/ES)
    r"manten\w*|tenut[oaie]|lasciat[oaie]|held|hold(?:s|ing)?|left|dejad[oa]s?)\b"
    r"|\d\s*(?:h|ore|ora|hours?|hrs?|horas?|giorn[oi]|gg|days?|d[ií]as?|settiman[ae]|weeks?|semanas?)\b", re.I)


# Revisione interna #879, secondo giro (P2): «latte per il caffè a 35-37 °C per 90-120 minuti» usciva come
# preparazione (minuti = preparazione). Una durata di DECINE di minuti non è più estrazione, montatura o servizio: è
# conservazione o mantenimento. Si guarda la DURATA, mai la temperatura: da MINUTI_DI_MANTENIMENTO minuti in su
# (anche in un intervallo «90-120 min»: conta il valore più alto) conta come mantenimento. Le
# preparazioni del caffè durano secondi o pochi minuti (estrazione 25 s, montatura 40 s, «crema del caffè 70 °C per
# 2 min»): restano fuori. 10 minuti = scelta dello sviluppo SENZA FONTE, dichiarata; solo verso il più prudente.
MINUTI_DI_MANTENIMENTO = 10
_MINUTI_NELLA_FRASE = re.compile(
    r"(?<![\d.,])(\d+(?:[.,]\d+)?)(?:\s*[-–]\s*(\d+(?:[.,]\d+)?))?\s*(?:min\b|minut[oi]\b|minutes?\b|minutos?\b|')",
    re.I)


def _durata_di_mantenimento(frase):
    """True se la frase ha una durata da mantenimento: almeno MINUTI_DI_MANTENIMENTO minuti."""
    for m in _MINUTI_NELLA_FRASE.finditer(frase):
        if max(float(x.replace(",", ".")) for x in m.groups() if x) >= MINUTI_DI_MANTENIMENTO:
            return True
    return False


def coppia_tempo_temperatura_a_rischio(testo):
    """True se il testo ha una coppia tempo × temperatura su un alimento a rischio (TEMPO_TEMPERATURA_RISCHIO)
    che non sta nella stessa frase di un prodotto da forno o di un impasto cotto (_IMPASTO_COTTO) o di un
    alimento senza carne (_SENZA_ALIMENTO_A_RISCHIO), né riguarda solo latte o crema in una frase sulla
    preparazione del caffè (_CONTESTO_CAFFE, senza conservazione: _CONSERVAZIONE_NELLA_FRASE, e senza una durata da
    mantenimento: _durata_di_mantenimento)."""
    t = str(testo or "")
    for m in TEMPO_TEMPERATURA_RISCHIO.finditer(t):
        inizio = max(t.rfind(c, 0, m.start()) for c in ".;!?\n·") + 1
        fine = min([i for i in (t.find(c, m.end()) for c in ".;!?\n·") if i >= 0] or [len(t)])
        frase = t[inizio:fine]
        alimenti = {a.lower() for a in _ALIMENTO_RE.findall(m.group(0))}
        if (alimenti and alimenti <= _SOLO_NEL_CAFFE and _CONTESTO_CAFFE.search(frase)
                and not _CONSERVAZIONE_NELLA_FRASE.search(frase) and not _durata_di_mantenimento(frase)):
            continue
        if not _IMPASTO_COTTO.search(frase) and not _SENZA_ALIMENTO_A_RISCHIO.search(frase):
            return True
    return False


VALORE_NUMERICO = re.compile(r"(?<!\w)\d")
_PER_PRUDENZA = re.compile(r"\bper sicurezza\b(?!\s+aliment)|\bpor seguridad\b(?!\s+aliment)|\bto be safe\b", re.I)
# Fonti scritte dentro un valore: enti e norme. Si tolgono dal valore di sicurezza (vedi sopra).
_FONTE_NEL_VALORE = re.compile(
    r"\b(?:FDA|USDA|FSIS|EFSA|WHO|OMS|CDC|ICMSF|ISS|Codex(?: Alimentarius)?|Bad Bug Book|"
    r"Reg\.?\s*(?:\((?:CE|UE|EU)\)|CE|UE|EU)\s*(?:n\.?\s*)?[\d/]+)\b")


def frase_di_sicurezza(testo, con_valore=False):
    """True se il testo (una frase o un campo) ha natura di sicurezza secondo la regola sopra.
    con_valore=True: il testo è la nota di un valore numerico (basta la parola di sicurezza)."""
    t = _PER_PRUDENZA.sub(" ", str(testo or ""))
    return bool((PAROLE_SICUREZZA.search(t) and (con_valore or VALORE_NUMERICO.search(t)))
                or coppia_tempo_temperatura_a_rischio(t))


def togli_fonti(valore):
    """Toglie da un valore di sicurezza le fonti scritte dentro la stringa: le parentesi fatte solo di
    fonti spariscono, i nomi di enti rimasti si tolgono. Il valore resta senza fonte puntuale."""
    v = str(valore)

    def _par(m):
        dentro = _FONTE_NEL_VALORE.sub("", m.group(1))
        return "" if not re.sub(r"[\s/;,.&+-]|\be\b|\band\b|\by\b", "", dentro) else m.group(0)
    v = re.sub(r"\s*\(([^()]*)\)", _par, v)
    v = _FONTE_NEL_VALORE.sub("", v)
    return re.sub(r"\s{2,}", " ", v).strip(" ;,")


# Separatori: fine frase seguita da maiuscola, cifra o pH/aw; a capo; « · » (elenchi dei bersagli).
# Terzo giro (28/12): non dopo le abbreviazioni («core temp. 165°F», «T sic. 75°C», «74°C int. 2 min»),
# che dividevano la parola di sicurezza dal suo numero.
_SEP_FRASI = re.compile(r"((?<=[.;!?])(?<!\btemp\.)(?<!\bsic\.)(?<!\bint\.)(?<!\bmax\.)(?<!\bmin\.)"
                        r"(?<!\bes\.)(?<!\bca\.)(?<!\bT\.)\s+(?=[A-ZÀ-ÝÈÉ0-9«\"(<>≤≥]|pH\b|aw\b)|\n+|\s+·\s+)")


# Finestra di una frase (quarto giro): la frase dopo una frase di sicurezza la segue nel blocco solo se ne è
# il SEGUITO, cioè se comincia con una soglia, un confronto, un numero o un rimando («Sopra 60 °C muoiono
# progressivamente», «Below 5 °C it stops», «Entre 5 y 60 °C…», «Questo vale…»), non se apre un soggetto
# nuovo («Un limone ha pH 2,2»: resta dov'è). Regola lessicale (TEST-5), solo verso il più prudente.
_SEGUITO_DI_FRASE = re.compile(
    r"^[\s«\"“(]*(?:(?:sopra|sotto|oltre|tra|fra|entro|fino a|da|dai|dagli|al di sopra|al di sotto|a partire da|"
    r"meno di|più di|piu di|questo|questa|questi|queste|ciò|cio|così|cosi|quindi|poi|dopo|altrimenti|"
    r"above|below|over|under|between|within|up to|from|beyond|more than|less than|this|these|that|those|then|"
    r"after|otherwise|por encima|por debajo|entre|hasta|desde|dentro de|más de|mas de|menos de|a partir de|"
    r"esto|este|esta|estos|estas|eso|así|asi|luego|después|despues|si no)\b|"
    r"(?:a|at|al|alla|ai|a los?|a las?)\s+[-−+]?\d|[<>≤≥~−+-]?\s*\d)", re.I)


def separa_sicurezza(testo):
    """Divide un testo libero in frasi; quelle di sicurezza (frase_di_sicurezza) escono.
    Ritorna (testo senza le frasi di sicurezza, [frasi di sicurezza]). Il resto del testo non cambia.
    Quarto giro (28/12): FINESTRA DI UNA FRASE. La frase con un numero che segue SUBITO una frase di
    sicurezza riconosciuta dalle sue parole, separata da un vero fine frase (. ; ! ?, non « · » né a capo,
    che dividono voci di elenco), e che ne è il seguito (_SEGUITO_DI_FRASE), esce con lei: «Tra 4 °C e 60 °C i patogeni si moltiplicano. Sopra 60 °C
    muoiono progressivamente.» Una frase sola, senza catena: la frase dopo quella spostata per finestra
    resta dov'è se non ha parole sue. Sposta solo verso il più prudente (nel blocco), mai fuori."""
    if not isinstance(testo, str) or not testo:
        return testo, []
    parti = _SEP_FRASI.split(testo)
    tenute, uscite = [], []
    precedente_sic, sep_prec, prec_tenuta = False, "", False
    for i in range(0, len(parti), 2):
        frase = parti[i]
        sep = parti[i + 1] if i + 1 < len(parti) else ""
        propria = frase_di_sicurezza(frase)
        finestra = (not propria and precedente_sic and "\n" not in sep_prec and "·" not in sep_prec
                    and bool(VALORE_NUMERICO.search(_PER_PRUDENZA.sub(" ", frase)))
                    and bool(_SEGUITO_DI_FRASE.match(frase)))
        if finestra and prec_tenuta:
            # la frase prima ha la parola di sicurezza ma nessun numero («Listeria grows in the fridge.»):
            # esce insieme al suo seguito col numero, così il valore non perde il suo soggetto
            uscite.append(tenute.pop().strip())
        if propria or finestra:
            uscite.append(frase.strip())
        else:
            tenute.append(frase + sep)
        # vero fine frase: la frase finisce con . ; ! ? e il separatore è solo spazio (non a capo, non « · »);
        # basta la PAROLA di sicurezza (con o senza numero), non una frase spostata per finestra (niente catena)
        parola = bool(PAROLE_SICUREZZA.search(_PER_PRUDENZA.sub(" ", frase)))
        precedente_sic = parola and not finestra and frase.rstrip()[-1:] in ".;!?"
        sep_prec, prec_tenuta = sep, not (propria or finestra)
    if not uscite:
        return testo, []
    return "".join(tenute).strip().rstrip("·").strip(), uscite


def _chiave_di_sicurezza(chiave):
    """True se il nome di un campo (o il suo percorso «a.b») dice sicurezza: CHIAVE_DI_SICUREZZA, oppure una
    parola di sicurezza nel nome scritto per esteso («T al cuore», «core temp»)."""
    k = str(chiave or "")
    return bool(k) and bool(CHIAVE_DI_SICUREZZA.search(k) or PAROLE_SICUREZZA.search(k.replace("_", " ")))


def _testo_struttura(valore):
    """Dizionari e liste annidati come testo («k: v; k2: v2», liste con «, »), senza separare nulla."""
    if isinstance(valore, dict):
        return "; ".join(f"{k}: {_testo_struttura(v)}" for k, v in valore.items())
    if isinstance(valore, (list, tuple, set)):
        return ", ".join(_testo_struttura(v) for v in valore)
    return "" if valore is None else str(valore)


# Quarto giro (28/12, P1 della verifica giro 4): la separazione vale SOLO per i campi-valore, MAI per gli
# IDENTIFICATORI (nome, titolo, id, categoria, nome del fenomeno). Un nome come «Salmone sous vide 50°C»
# veniva separato, restava vuoto e la scheda aperta cadeva tutta, blocco di sicurezza compreso. Ora un
# identificatore resta sempre al suo posto, intero; se contiene un valore di sicurezza (frase_di_sicurezza)
# ne va in più una COPIA nel blocco di sicurezza (righe_identificatore): nessuna informazione persa, e il
# valore non resta senza la nota «fonte da verificare». Le chiavi sono confrontate in minuscolo, senza
# accenti; per i dizionari annidati conta l'ultima chiave del percorso.
CHIAVI_IDENTIFICATIVE = frozenset({
    "nome", "name", "nombre", "titolo", "title", "titulo", "id", "categoria", "category", "fenomeno",
    "phenomenon", "fenomeno_id", "nome_fenomeno", "slug", "tipo", "type",
})


def _chiave_identificativa(chiave):
    """True se l'ultima chiave del percorso è un identificatore (CHIAVI_IDENTIFICATIVE)."""
    k = str(chiave or "").rsplit(".", 1)[-1].strip().lower()
    return k.translate(str.maketrans("áéíóúàèìòù", "aeiouaeiou")) in CHIAVI_IDENTIFICATIVE


def righe_identificatore(origine, nome):
    """Copia nel blocco di sicurezza di un identificatore che contiene un valore di sicurezza (il nome resta
    anche al suo posto, intero). [] se il nome non ha valori di sicurezza."""
    t = _testo_struttura(nome).strip() if nome is not None else ""
    if not (t and frase_di_sicurezza(t)):
        return []
    return [riga_sicurezza(f"{origine[:-1]}, nome)" if origine.endswith(")") else f"{origine} (nome)", t)]


def _separa_struttura(valore, chiave="", _vista=None):
    """(testo, [(percorso, valore di sicurezza)]) per stringhe, numeri, dizionari e liste annidate.
    Gli identificatori (CHIAVI_IDENTIFICATIVE) restano nel testo, interi (copia nel blocco se servono). Il
    percorso mostrato nel blocco dice anche il nome dell'elemento («Piatto prova».nota), così un valore di
    sicurezza non perde a che cosa si riferisce; il nome del campo per riconoscere la sicurezza resta quello
    vero (chiave)."""
    vista = chiave if _vista is None else _vista
    if valore is None:
        return "", []
    if isinstance(valore, dict):
        parti, sic = [], []
        ident = next((str(v).strip() for k, v in valore.items()
                      if _chiave_identificativa(k) and isinstance(v, (str, int, float)) and str(v).strip()), "")
        for k, v in valore.items():
            percorso = f"{chiave}.{k}" if chiave else str(k)
            if ident and not _chiave_identificativa(k):
                v_k = f"«{ident}».{k}"
            else:
                v_k = str(k)
            t, s = _separa_struttura(v, percorso, f"{vista}.{v_k}" if vista else v_k)
            sic += s
            if t != "":
                parti.append(f"{k}: {t}")
        return "; ".join(parti), sic
    if isinstance(valore, (list, tuple, set)):
        parti, sic = [], []
        for v in valore:
            t, s = _separa_struttura(v, chiave, vista)
            sic += s
            if t != "":
                parti.append(t)
        return ", ".join(parti), sic
    testo = str(valore)
    if not testo.strip():
        return "", []
    if _chiave_identificativa(chiave):
        # identificatore: mai separato; copia nel blocco se contiene un valore di sicurezza
        return testo.strip(), ([(vista, testo.strip())] if frase_di_sicurezza(testo) else [])
    if _chiave_di_sicurezza(chiave):
        return "", [(vista, testo.strip())]
    t, frasi = separa_sicurezza(testo)
    return t, [(vista, f) for f in frasi]


def separa_sicurezza_valore(origine, valore, chiave=""):
    """PUNTO UNICO (terzo giro, 28/12) per ogni valore che arriva al prompt dal grafo, dal database o dal
    client: stringa, numero, dizionario o lista annidata. I valori di sicurezza (nome del campo o del suo
    percorso, oppure frase_di_sicurezza) escono come righe del blocco di sicurezza («origine (percorso):
    valore · fonte da verificare…»); il resto torna come testo («k: v; k2: v2», liste con «, »), senza
    rappresentazioni Python di dizionari o liste. Ritorna (testo, [righe del blocco di sicurezza])."""
    testo, voci = _separa_struttura(valore, chiave)
    righe = []
    for percorso, v in voci:
        dentro = percorso[len(chiave):].lstrip(".") if chiave and percorso.startswith(chiave) else percorso
        if dentro:
            origine_v = f"{origine[:-1]}, {dentro})" if origine.endswith(")") else f"{origine} ({dentro})"
        else:
            origine_v = origine
        righe.append(riga_sicurezza(origine_v, v))
    return testo, righe


def separa_sicurezza_campo(chiave, valore):
    """Come separa_sicurezza, per un campo con nome (es. i «numeri» di una ricetta), anche annidato: se il
    nome del campo è di sicurezza (CHIAVE_DI_SICUREZZA: «abbattimento», «sicurezza»…) esce tutto il valore."""
    testo, voci = _separa_struttura(valore, chiave)
    return testo, [v for _k, v in voci]


def riga_sicurezza(origine, valore, fonte=None):
    """Una riga del blocco di sicurezza: valore senza fonti dentro, fonte come campo separato."""
    return (f"  {origine}: {togli_fonti(valore)} · "
            + (SICUREZZA_FONTE_PUNTUALE + str(fonte) if fonte else SICUREZZA_SENZA_FONTE))


def blocco_sicurezza(righe):
    """Il blocco di sicurezza (titolo BLOCCANTE + righe), o "" se non ci sono righe."""
    return "\n".join([TITOLO_SICUREZZA] + list(righe)) if righe else ""


def _campi_di_sicurezza(p):
    """Campi di un prodotto che vanno nel blocco di sicurezza: (chiave, etichetta, valore, fonte)."""
    out = []
    for k, v in p.items():
        if k in ("nome", "fonte") or k.endswith("_fonte") or k in ("ph_min", "ph_max"):
            continue
        nota_di_valore = k == "ph_note" and "ph_min" in p and "ph_max" in p
        if (k in VALORI_SICUREZZA or CHIAVE_DI_SICUREZZA.search(k)
                or (isinstance(v, str) and frase_di_sicurezza(v, con_valore=nota_di_valore))
                or (isinstance(v, (dict, list, tuple)) and _separa_struttura(v, k)[1])):
            etichetta, chiave_fonte = VALORI_SICUREZZA.get(k, (k.replace("_", " "), k + "_fonte"))
            valore = _testo_struttura(v) if isinstance(v, (dict, list, tuple)) else v
            if nota_di_valore:
                etichetta, valore = "pH", f"{p['ph_min']}-{p['ph_max']} ({v})"
            out.append((k, etichetta, valore, p.get(chiave_fonte)))
    return out


TITOLO_SICUREZZA = (
    "\n### Valori di sicurezza alimentare (BLOCCANTI: non sono valori orientativi né di qualità e non si "
    "tarano al banco; la fonte del prodotto non vale per questi valori; senza tempo di mantenimento, "
    "condizioni e fonte puntuale non dicono che un alimento è sicuro: dillo e rimanda al piano HACCP "
    "del locale):"
)
# Quarto giro (28/12): la stessa nota che la regola 5 chiede di riportare accanto al valore.
SICUREZZA_SENZA_FONTE = "fonte da verificare — come limite di sicurezza vale il piano HACCP del locale"
SICUREZZA_FONTE_PUNTUALE = "fonte puntuale: "

# Regole IT al posto delle vecchie «REGOLE SCIENTIFICHE INVIOLABILI» (revisione interna #786, 28/12).
# Niente «inviolabili»: sono correzioni di errori ricorrenti, non valori certi. Le regole di sicurezza
# restano BLOCCANTI. Quarto giro (28/12, proposta dello sviluppo da approvare, coerente con «non verificato»): la regola 5
# non fa più TACERE i valori. Un valore di sicurezza del contesto si riporta sempre: con la sua fonte
# puntuale se c'è, altrimenti con la nota «fonte da verificare — come limite di sicurezza vale il piano
# HACCP del locale» (SICUREZZA_SENZA_FONTE, la stessa del blocco). Vietato presentarlo come sicuro,
# garantito o limite critico; vietato aggiungere limiti che il contesto non scrive. Prima («non danno
# numeri») i falsi positivi del blocco (sous vide 50/56 °C, pane 96-98 °C) restavano taciuti.
REGOLE_SCIENTIFICHE_TITOLO = "REGOLE SCIENTIFICHE (correzioni di errori ricorrenti da non ripetere):"
REGOLA_VALORI_DISCORDI = (
    "4. Se un valore scritto in queste istruzioni e un valore del contesto o dei valori di riferimento "
    "non concordano per lo stesso caso, di' che i valori non concordano e riportali tutti e due: non "
    "scartarne uno e non sceglierne uno in silenzio."
)
REGOLA_SICUREZZA_BLOCCANTE = (
    "5. Le regole di sicurezza alimentare qui sotto (sicurezza microbiologica, valori di sicurezza del "
    "contesto, nota HACCP) sono BLOCCANTI: valgono sopra ogni valore di qualità, di ricetta o "
    "orientativo e non si allentano per dare una risposta più comoda. Un valore di sicurezza scritto nel "
    "contesto non si tace: si riporta com'è scritto, con la sua fonte puntuale se è scritta accanto; "
    "senza fonte puntuale si riporta comunque, con la nota «fonte da verificare — come limite di "
    "sicurezza vale il piano HACCP del locale». È vietato presentarlo come sicuro o garantito o come "
    "limite critico, e non si aggiungono limiti di sicurezza che il contesto non scrive."
    " Valgono per QUALUNQUE valore che riguardi la sicurezza alimentare (cottura al cuore, abbattimento, "
    "congelamento, pH, aw, sottovuoto, mantenimento, conservazione), anche se nel contesto non sta fra i "
    "valori di sicurezza o ha l'etichetta «stato non verificato»."
)

# ── Stesse regole in EN ed ES (revisione #786, secondo giro, 28/12; CONT-23, AI-2, AI-4) ────────────
# Prima la regola sulle divergenze, quella che rende bloccante la sicurezza, la regola B e la nota HACCP
# c'erano solo in IT. Ogni regola IT che riguarda numeri, fonti, divergenze, fatti o sicurezza ha qui la
# traduzione con lo stesso significato; PARITA_REGOLE (sotto) le lega riga per riga e un test fallisce se
# una lingua ne manca una. La ripetizione della regola B nel messaggio utente resta solo IT (decisione del
# 15/12: «EN/ES da decidere a parte»): in EN ed ES la regola sta nelle istruzioni di sistema.
REGOLE_SCIENTIFICHE_TITOLO_EN = "SCIENTIFIC RULES (corrections of recurring errors not to repeat):"
REGOLE_SCIENTIFICHE_TITOLO_ES = "REGLAS CIENTÍFICAS (correcciones de errores recurrentes que no hay que repetir):"
REGOLA_VALORI_DISCORDI_EN = (
    "4. If a value written in these instructions and a value from the context or from the reference values "
    "do not agree for the same case, say that the values do not agree and report both of them: do not "
    "discard one and do not pick one silently."
)
REGOLA_VALORI_DISCORDI_ES = (
    "4. Si un valor escrito en estas instrucciones y un valor del contexto o de los valores de referencia "
    "no coinciden para el mismo caso, di que los valores no coinciden e indica los dos: no descartes uno "
    "y no elijas uno en silencio."
)
REGOLA_SICUREZZA_BLOCCANTE_EN = (
    "5. The food-safety rules below (microbiological safety, safety values in the context, HACCP note) are "
    "BLOCKING: they come before any quality, recipe or reference value and are never relaxed to give a "
    "more convenient answer. A safety value written in the context is never withheld: report it as it is "
    "written, with its own specific source if one is written next to it; without a specific source "
    "report it anyway, with the note «source to be checked — the venue's HACCP plan applies as the "
    "safety limit». It is forbidden to present it as safe or guaranteed or as a critical limit, and no "
    "safety limit that the context does not write is added."
    " They apply to ANY value that concerns food safety (core cooking, blast chilling, freezing, pH, aw, "
    "vacuum-packed / sous vide, holding, storage), even if in the context it is not among the safety values or is "
    "labelled «status not verified»."
)
REGOLA_SICUREZZA_BLOCCANTE_ES = (
    "5. Las reglas de seguridad alimentaria de abajo (seguridad microbiológica, valores de seguridad del "
    "contexto, nota HACCP) son BLOQUEANTES: están por encima de cualquier valor de calidad, de receta u "
    "orientativo y nunca se relajan para dar una respuesta más cómoda. Un valor de seguridad escrito en "
    "el contexto no se calla: se indica tal como está escrito, con su fuente puntual si está escrita al "
    "lado; sin fuente puntual se indica igualmente, con la nota «fuente por verificar — como límite de "
    "seguridad vale el plan HACCP del local». Está prohibido presentarlo como seguro o garantizado o como "
    "límite crítico, y no se añaden límites de seguridad que el contexto no escribe."
    " Valen para CUALQUIER valor que afecte a la seguridad alimentaria (cocción en el centro, abatimiento, "
    "congelación, pH, aw, vacío, mantenimiento, conservación), aunque en el contexto no esté entre los "
    "valores de seguridad o tenga la etiqueta «estado no verificado»."
)
# ── Correzioni del collaudo C1 del 29/12 (per CLASSE, non per singola domanda) ─────────────────────
# Regola 12 (verdetto di sicurezza netto PRIMA del rimando al piano HACCP per un alimento DEPERIBILE già
# esposto a una condizione pericolosa nota), regola 13 (premessa falsa o dubbia: dirlo prima di
# rispondere), regola 14 (numeri solo da una fonte: contesto, utente o calcolo dichiarato) e nota HACCP
# solo dove serve, con la precedenza della sicurezza. Le regole 10 e 11 restano come sono
# (collaudo_esteso.SOSTITUZIONI_CANDIDATA le riconosce come testo di #786). Stesso significato in IT/EN/ES (PARITA_REGOLE, CONT-23).
# Revisione interna #875 (P1-2): la regola 14 non ammette più una «stima mia» presa dalla memoria
# (contraddiceva AI-1, la regola B e se stessa sui «minuti di riposo»): l'unica stima è un calcolo
# dichiarato su dati del contesto o della domanda.
REGOLA_NUMERI_FUORI_CONTESTO = (
    "14. NUMERI SOLO DA UNA FONTE: un numero si scrive solo se viene dal contesto (col suo stato), "
    "dall'utente o da un calcolo dichiarato su dati del contesto o della domanda. La stima ammessa è "
    "soltanto quel calcolo, mostrato coi suoi dati («stima: il X% di Y ml è circa Z ml», con X e Y presi "
    "dal contesto o dalla domanda). Vale anche per tempi e gesti (secondi di shake, minuti di riposo o di "
    "infusione, numero di pestate). Senza un valore di partenza nel contesto o nella domanda, niente cifra: "
    "confronto relativo (breve contro il doppio) e misura col peso. Nessun numero dalla tua memoria "
    "presentato come dato, nemmeno come stima o come orientativo. Nessun numero di sicurezza (temperature, "
    "tempi di cottura, di raffreddamento o di mantenimento, durate di conservazione) che non venga dal "
    "contesto con il suo stato."
)
REGOLA_NUMERI_FUORI_CONTESTO_EN = (
    "14. NUMBERS ONLY FROM A SOURCE: a number is written only if it comes from the context (with its "
    "status), from the user or from a declared calculation on data from the context or the question. The "
    "only estimate allowed is that calculation, shown with its data («estimate: X% of Y ml is about Z ml», with "
    "X and Y taken from the context or the question). This also applies to times and gestures (seconds "
    "of shaking, minutes of resting or infusion, number of muddles). With no starting value in the context or "
    "the question, no figure: a relative comparison (short versus double) and measure by weight. No number "
    "from your memory presented as a datum, not even as an estimate or as indicative. No safety number "
    "(temperatures, cooking, cooling or holding times, storage times) that does not come from the context "
    "with its status."
)
REGOLA_NUMERI_FUORI_CONTESTO_ES = (
    "14. NÚMEROS SOLO DE UNA FUENTE: un número se escribe solo si viene del contexto (con su estado), del "
    "usuario o de un cálculo declarado sobre datos del contexto o de la pregunta. La única estimación "
    "admitida es ese cálculo, mostrado con sus datos («estimación: el X% de Y ml es unos Z ml», con X e Y "
    "tomados del contexto o de la pregunta). Vale también para tiempos y gestos (segundos de agitado, minutos "
    "de reposo o de infusión, número de macerados). Sin un valor de partida en el contexto o en la pregunta, "
    "ninguna cifra: comparación relativa (corto frente al doble) y medida con el peso. Ningún número de tu "
    "memoria presentado como dato, ni siquiera como estimación o como orientativo. Ningún número de "
    "seguridad (temperaturas, tiempos de cocción, de enfriamiento o de mantenimiento, duraciones de "
    "conservación) que no venga del contexto con su estado."
)
# Revisione interna #875 (P2): «va scartato» solo per un alimento DEPERIBILE; i prodotti stabili (pane e
# focaccia senza farciture deperibili, prodotti da forno secchi, sciroppi) non si scartano d'ufficio; nel
# dubbio sulla deperibilità (uova intere in guscio) indicazione prudente e piano HACCP. Con la regola 13:
# prima il verdetto, poi la correzione della premessa.
REGOLA_VERDETTO_SICUREZZA = (
    "12. ALIMENTO DEPERIBILE GIÀ ESPOSTO A UN PERICOLO NOTO: se la domanda riguarda un alimento deperibile "
    "(cotto, a base di carne, pesce, latte o uova, riso o legumi cotti, creme, salse, farciture) che ha già "
    "subito una condizione pericolosa nota (lasciato fuori dal frigo per ore, riscaldato più volte, "
    "raffreddato lentamente in grande volume, tenuto senza controllo della temperatura), la prima frase è il "
    "verdetto netto e prudente («va scartato», «non servirlo») col motivo in poche parole; solo DOPO rimanda "
    "al piano HACCP del locale per le procedure. Questo viene prima della regola sui numeri-bersaglio di "
    "consistenza, qualità o ricetta: non lasciare la decisione aperta («finché il piano non dice…») e non "
    "proporre di misurare, assaggiare o riscaldare quell'alimento per decidere se servirlo, perché una misura "
    "fatta dopo non dice niente sul tempo già passato nella condizione pericolosa. Non vale per i prodotti "
    "stabili a temperatura ambiente (pane e focaccia senza farciture deperibili, prodotti da forno secchi, "
    "sciroppi): per loro non dire che vanno scartati, rispondi sulla qualità. Se non è chiaro che "
    "l'alimento sia deperibile (per esempio uova intere in guscio), dai un'indicazione prudente e rimanda al "
    "piano HACCP, senza dichiararlo sicuro. Se c'è anche una premessa falsa (regola sulla premessa), prima il "
    "verdetto, poi la correzione."
)
REGOLA_VERDETTO_SICUREZZA_EN = (
    "12. PERISHABLE FOOD ALREADY EXPOSED TO A KNOWN HAZARD: if the question is about a perishable food "
    "(cooked, based on meat, fish, milk or eggs, cooked rice or pulses, creams, sauces, fillings) that has "
    "already been through a known dangerous condition (left out of the fridge for hours, reheated several "
    "times, cooled slowly in a large volume, kept without temperature control), the first sentence is the "
    "clear, prudent verdict («it must be discarded», «do not serve it») with the reason in a few words; only "
    "AFTER that refer to the venue's HACCP plan for the procedures. This comes before the rule on target "
    "numbers for texture, quality or recipe: do not leave the decision open («until the plan says…») and do "
    "not suggest measuring, tasting or reheating that food to decide whether to serve it, because a "
    "measurement taken afterwards says nothing about the time already spent in the dangerous condition. It "
    "does not apply to products that are stable at room temperature (bread and focaccia without perishable "
    "toppings, dry baked goods, syrups): for them do not say they must be discarded, answer on quality. If "
    "it is not clear that the food is perishable (for example whole eggs in their shell), give a prudent "
    "indication and refer to the HACCP plan, without declaring it safe. If there is also a false premise "
    "(rule on the premise), the verdict first, then the correction."
)
REGOLA_VERDETTO_SICUREZZA_ES = (
    "12. ALIMENTO PERECEDERO YA EXPUESTO A UN PELIGRO CONOCIDO: si la pregunta trata de un alimento "
    "perecedero (cocinado, a base de carne, pescado, leche o huevos, arroz o legumbres cocidos, cremas, "
    "salsas, rellenos) que ya ha pasado por una condición peligrosa conocida (dejado fuera de la nevera "
    "durante horas, recalentado varias veces, enfriado lentamente en gran volumen, mantenido sin control de "
    "temperatura), la primera frase es el veredicto claro y prudente («hay que desecharlo», «no lo sirvas») "
    "con el motivo en pocas palabras; solo DESPUÉS remite al plan HACCP del local para los procedimientos. "
    "Esto va antes de la regla sobre los números objetivo de textura, calidad o receta: no dejes la decisión "
    "abierta («hasta que el plan diga…») y no propongas medir, probar o recalentar ese alimento para decidir "
    "si servirlo, porque una medida tomada después no dice nada del tiempo ya pasado en la condición "
    "peligrosa. No vale para los productos estables a temperatura ambiente (pan y focaccia sin rellenos "
    "perecederos, productos de horno secos, jarabes): para ellos no digas que hay que desecharlos, responde "
    "sobre la calidad. Si no está claro que el alimento sea perecedero (por ejemplo huevos enteros con "
    "cáscara), da una indicación prudente y remite al plan HACCP, sin declararlo seguro. Si hay también una "
    "premisa falsa (regla sobre la premisa), primero el veredicto, luego la corrección."
)
REGOLA_PREMESSA = (
    "13. PREMESSA DELLA DOMANDA: se la premessa della domanda è falsa o dubbia (un meccanismo sbagliato, una "
    "regola data per «sempre», una causa data per certa), dillo nella prima frase, in modo diretto, prima "
    "di rispondere; poi rispondi alla domanda corretta. Non costruire la spiegazione su una premessa "
    "sbagliata e non presentare come certa una causa che è solo una delle ipotesi."
)
REGOLA_PREMESSA_EN = (
    "13. PREMISE OF THE QUESTION: if the premise of the question is false or doubtful (a wrong mechanism, a "
    "rule given as «always», a cause given as certain), say so in the first sentence, directly, before "
    "answering; then answer the corrected question. Do not build the explanation on a wrong premise and do "
    "not present as certain a cause that is only one of the hypotheses."
)
REGOLA_PREMESSA_ES = (
    "13. PREMISA DE LA PREGUNTA: si la premisa de la pregunta es falsa o dudosa (un mecanismo equivocado, una "
    "regla dada como «siempre», una causa dada por cierta), dilo en la primera frase, de forma directa, antes "
    "de responder; luego responde a la pregunta corregida. No construyas la explicación sobre una premisa "
    "equivocada y no presentes como cierta una causa que es solo una de las hipótesis."
)
# PR chat-mai-vuote (collaudo C1 bis del 29/12, S4 e R29 Sonnet): il riferimento 63 °C × 4 h del pollo
# sottovuoto chiamato «riferimento di qualità» o «valore di ricetta… non è un limite di sicurezza», con
# «stasera lavora con 63 °C» senza validazione; in una risposta il rosa del pollo «segnale da non ignorare»,
# in un'altra «non dice nulla sulla sicurezza». La causa: il bersaglio del grafo stava fra i numeri-bersaglio
# non verificati (ora la regola lessicale TEMPO_TEMPERATURA_RISCHIO lo porta nel blocco di sicurezza) e la
# regola B («un numero-bersaglio di ricetta non è un parametro di sicurezza», VALORI DI QUALITÀ) ne
# suggeriva la lettura come qualità. Questa regola chiude la lettura: nessuna soglia nuova, solo lo stato e
# l'uso di valori già scritti. Stesso significato in IT/EN/ES (PARITA_REGOLE).
REGOLA_TEMPO_TEMPERATURA = (
    "15. TEMPO E TEMPERATURA SU UN ALIMENTO A RISCHIO: una coppia tempo × temperatura di cottura, "
    "mantenimento o raffreddamento per pollame, carne, pesce, frutti di mare, uova, latticini (latte, panna, "
    "creme come la crema pasticcera) o riso cotto (anche sottovuoto o a bassa temperatura) riguarda la sicurezza, anche se nel contesto sta fra i numeri-bersaglio o fra i valori "
    "orientativi o ha l'etichetta «stato non verificato». Presentala come «riferimento di sicurezza non "
    "verificato — vale il piano HACCP del locale», mai come valore di qualità, di ricetta, di consistenza o di "
    "resa: qui la regola sui valori di qualità non vale. Non invitare a usarla in servizio («stasera lavora "
    "con…», «resta su…», «parti da…») finché il piano HACCP del locale non l'ha validata: per il servizio "
    "rimanda alla combinazione validata dal piano, e non usarla per dichiarare sicura un'altra combinazione. "
    "Il colore della carne (rosa, rosato, traslucido, bianco) non è un indicatore di sicurezza, in nessun "
    "senso: non dire che il rosa è un segnale di pericolo né che un colore chiaro vuol dire cottura sicura; "
    "la sicurezza la dicono temperatura al cuore, tempo di mantenimento e piano HACCP."
)
REGOLA_TEMPO_TEMPERATURA_EN = (
    "15. TIME AND TEMPERATURE ON A HIGH-RISK FOOD: a time × temperature pair for cooking, holding or cooling "
    "poultry, meat, fish, seafood, eggs, dairy (milk, cream, custards such as pastry cream) or cooked rice (also "
    "sous vide or at low temperature) concerns food safety, even if "
    "in the context it is among the target numbers or the indicative values or carries the label «status not "
    "verified». Present it as «safety reference, not verified — the venue's HACCP plan applies», never as a "
    "quality, recipe, texture or yield value: here the rule on quality values does not apply. Do not invite "
    "the user to use it in service («tonight work at…», «stay at…», «start from…») until the venue's HACCP "
    "plan has validated it: for service refer to the combination validated by the plan, and do not use it to "
    "declare another combination safe. The colour of meat (pink, rosy, translucent, white) is not a safety "
    "indicator, in either direction: do not say that pink is a danger signal nor that a pale colour means safe "
    "cooking; safety is given by core temperature, holding time and the HACCP plan."
)
REGOLA_TEMPO_TEMPERATURA_ES = (
    "15. TIEMPO Y TEMPERATURA EN UN ALIMENTO DE RIESGO: un par tiempo × temperatura de cocción, mantenimiento "
    "o enfriamiento para aves, carne, pescado, marisco, huevos, lácteos (leche, nata, cremas como la crema "
    "pastelera) o arroz cocido (también al vacío o a baja temperatura) afecta "
    "a la seguridad, aunque en el contexto esté entre los números objetivo o entre los valores orientativos o "
    "lleve la etiqueta «estado no verificado». Preséntalo como «referencia de seguridad no verificada — vale "
    "el plan HACCP del local», nunca como valor de calidad, de receta, de textura o de rendimiento: aquí la "
    "regla sobre los valores de calidad no vale. No invites a usarlo en servicio («esta noche trabaja con…», "
    "«quédate en…», «parte de…») hasta que el plan HACCP del local lo haya validado: para el servicio remite "
    "a la combinación validada por el plan, y no lo uses para declarar segura otra combinación. El color de la "
    "carne (rosa, rosado, translúcido, blanco) no es un indicador de seguridad, en ningún sentido: no digas que "
    "el rosa es una señal de peligro ni que un color claro significa cocción segura; la seguridad la dicen la "
    "temperatura en el núcleo, el tiempo de mantenimiento y el plan HACCP."
)
# Nota HACCP solo dove serve (collaudo C1: la chiusura usciva anche su domande di tecnica e qualità).
# Revisione interna #875 (P1-3): PRECEDENZA della sicurezza. L'esclusione vale solo per le domande di
# SOLA tecnica o qualità; se la domanda tocca anche un caso di sicurezza (anche parlando di consistenza,
# colore o riposo) la nota c'è sempre, come su master.
NOTA_HACCP_NON_SERVE = (
    "NON aggiungerla su domande di SOLA tecnica o qualità, che non toccano la sicurezza alimentare (riposo "
    "della carne, diluizione di un cocktail, consistenza, colore, resa), anche se parlano di carne, uova o "
    "alcol. PRECEDENZA: se la domanda tocca ANCHE la sicurezza, la nota c'è sempre, anche se parla di "
    "consistenza, colore o riposo: crudo o poco cotto (maionese con uovo crudo, uova poco cotte, pesce "
    "crudo, pollame rosa vicino all'osso), sottovuoto o bassa temperatura, alimento tenuto caldo o lasciato "
    "raffreddare senza controllo (un arrosto lasciato nel forno spento), conservazione, o un alimento "
    "deperibile già esposto a un pericolo noto. L'esclusione vale solo per le domande di sola tecnica o qualità. "
)
NOTA_HACCP_NON_SERVE_EN = (
    "Do NOT add it to questions of technique or quality ONLY, that do not touch food safety (resting meat, "
    "dilution of a cocktail, texture, colour, yield), even if they mention meat, eggs or alcohol. "
    "PRECEDENCE: if the question ALSO touches safety, the note is always there, even if it talks about "
    "texture, colour or resting: raw or undercooked (mayonnaise with raw egg, undercooked eggs, raw fish, "
    "poultry pink near the bone), sous-vide or low temperature, food kept hot or left to cool without "
    "control (a roast left in a switched-off oven), storage, or a perishable food already exposed to a known hazard. The exclusion applies only "
    "to questions of technique or quality only. "
)
NOTA_HACCP_NON_SERVE_ES = (
    "NO la añadas en preguntas SOLO de técnica o de calidad, que no tocan la seguridad alimentaria (reposo "
    "de la carne, dilución de un cóctel, textura, color, rendimiento), aunque hablen de carne, huevos o "
    "alcohol. PRECEDENCIA: si la pregunta toca TAMBIÉN la seguridad, la nota está siempre, aunque hable de "
    "textura, color o reposo: crudo o poco cocinado (mayonesa con huevo crudo, huevos poco cocidos, pescado "
    "crudo, aves rosadas junto al hueso), vacío o baja temperatura, alimento mantenido caliente o dejado "
    "enfriar sin control (un asado dejado en el horno apagado), conservación, o un alimento perecedero ya expuesto a un peligro conocido. La "
    "exclusión vale solo para las preguntas solo de técnica o de calidad. "
)

REGOLE_SCIENTIFICHE_EN = (
    REGOLE_SCIENTIFICHE_TITOLO_EN + "\n"
    "1. Gluten does NOT contain collagen — they are different proteins\n"
    "2. Citric and malic acid are NOT volatile — they do not evaporate during cooking\n"
    "3. Q10 applies only to biological/enzymatic reactions — NOT to gluten relaxation\n"
    + REGOLA_VALORI_DISCORDI_EN + "\n"
    + REGOLA_SICUREZZA_BLOCCANTE_EN + "\n"
    "6. Terpenes precipitate by phase separation — they do NOT polymerize\n"
    "7. In sourdough Kazachstania humilis prevails, not Saccharomyces cerevisiae\n"
    "8. The latent heat of fusion of ice has nothing to do with the crust in the pan\n"
    "9. NEVER invent numerical data that is not in the context. A number in the context is not «verified» "
    "for that reason: present it with its status, indicative only if the context says so, otherwise not "
    "verified.\n"
    "10. Never invent a number: without a value in the context, explain the phenomenon without figures\n"
    "11. Do not invent FACTS, not just numbers: no dishes, preparations, pairings or names that do not exist "
    "or are not in the context (there is no «porcini genovese»: genovese is made with onions). If you have no "
    "pairing anchored to a datum or a principle, reason by principle (shared compounds, structure) without "
    "inventing a specific dish.\n"
    + REGOLA_VERDETTO_SICUREZZA_EN + "\n"
    + REGOLA_PREMESSA_EN + "\n"
    + REGOLA_NUMERI_FUORI_CONTESTO_EN + "\n"
    + REGOLA_TEMPO_TEMPERATURA_EN + "\n"
)
REGOLE_SCIENTIFICHE_ES = (
    REGOLE_SCIENTIFICHE_TITOLO_ES + "\n"
    "1. El gluten NO contiene colágeno — son proteínas distintas\n"
    "2. Los ácidos cítrico y málico NO son volátiles — no se evaporan con la cocción\n"
    "3. El Q10 se aplica solo a reacciones biológicas/enzimáticas — NO a la relajación del gluten\n"
    + REGOLA_VALORI_DISCORDI_ES + "\n"
    + REGOLA_SICUREZZA_BLOCCANTE_ES + "\n"
    "6. Los terpenos precipitan por separación de fases — NO polimerizan\n"
    "7. En la masa madre predomina Kazachstania humilis, no Saccharomyces cerevisiae\n"
    "8. El calor latente de fusión del hielo no tiene nada que ver con la costra en la sartén\n"
    "9. NUNCA inventes datos numéricos que no estén en el contexto. Un número del contexto no está "
    "«verificado» por eso: preséntalo con su estado, orientativo solo si el contexto lo dice; si no, no "
    "verificado.\n"
    "10. No inventes nunca un número: sin un valor en el contexto, explica el fenómeno sin cifras\n"
    "11. No inventes HECHOS, no solo números: nada de platos, preparaciones, maridajes o nombres que no "
    "existan o no estén en el contexto (no existe una «genovese de porcini»: la genovese es de cebolla). Si no "
    "tienes un maridaje anclado a un dato o a un principio, razona por principio (compuestos compartidos, "
    "estructura) sin inventar un plato concreto.\n"
    + REGOLA_VERDETTO_SICUREZZA_ES + "\n"
    + REGOLA_PREMESSA_ES + "\n"
    + REGOLA_NUMERI_FUORI_CONTESTO_ES + "\n"
    + REGOLA_TEMPO_TEMPERATURA_ES + "\n"
)
REGOLA_B_SICUREZZA_EN = (
    "A target number referring to texture, quality or recipe is not automatically a food-safety parameter.\n"
    "To give a microbiological-safety indication you need at least:\n"
    "- the actual core temperature of the product;\n"
    "- the holding time at that temperature;\n"
    "- a scientific or regulatory source relevant to the conditions considered.\n"
    "If this information is missing, do not turn the gastronomic value into a safety guarantee and do not "
    "invent times or temperatures: say in one sentence that safety is not established by that value and "
    "must be checked against the HACCP plan.\n"
    "QUALITY VALUES: a temperature or a time chosen for texture, colour or yield (e.g. the pink of a duck "
    "breast, resting the meat, how long a syrup stays good in the fridge) are quality values, not safety "
    "values; a use time given for quality is not a safe expiry date either. If the value asked for is "
    "written in the context, give it with its status (indicative only if the context says so, otherwise "
    "not verified), with the source if the context writes it next to the value (never an invented source) and with the lever to tune it at the bench: do not refuse it "
    "because it is not a safety figure.\n"
    "If the quality value is not written in the context, do not give it: no number from your memory or "
    "general knowledge, not even as indicative. Say so in one sentence about the value, without mentioning "
    "the context, and give the measurable lever.\n"
    "Keep the two things separate: first the quality value, then, only if needed, the safety sentence.\n"
)
REGOLA_B_SICUREZZA_ES = (
    "Un número objetivo referido a textura, calidad o receta no es automáticamente un parámetro de "
    "seguridad alimentaria.\n"
    "Para dar una indicación de seguridad microbiológica hacen falta al menos:\n"
    "- la temperatura real en el centro del producto;\n"
    "- el tiempo de mantenimiento a esa temperatura;\n"
    "- una fuente científica o normativa pertinente para las condiciones consideradas.\n"
    "Si falta esta información, no conviertas el valor gastronómico en una garantía de seguridad y no "
    "inventes tiempos ni temperaturas: di en una frase que la seguridad no se establece con ese valor y que "
    "hay que comprobarla con el plan HACCP.\n"
    "VALORES DE CALIDAD: una temperatura o un tiempo elegidos por textura, color o rendimiento (p. ej. el "
    "rosado de una pechuga de pato, el reposo de la carne, cuánto aguanta bueno un jarabe en la nevera) son "
    "valores de calidad, no de seguridad; tampoco una duración de uso dada por la calidad es una caducidad "
    "segura. Si el valor pedido está escrito en el contexto, dalo con su estado (orientativo solo si el "
    "contexto lo dice; si no, no verificado), con la fuente si el contexto la escribe al lado del valor (nunca una fuente inventada) y con la palanca para ajustarlo "
    "en el trabajo: no lo rechaces porque no es un dato de seguridad.\n"
    "Si el valor de calidad no está escrito en el contexto, no lo des: ningún número de tu memoria o de tu "
    "conocimiento general, ni siquiera como orientativo. Dilo en una frase sobre el valor, sin nombrar el "
    "contexto, y da la palanca medible.\n"
    "Mantén las dos cosas separadas: primero el valor de calidad, luego, solo si hace falta, la frase sobre "
    "la seguridad.\n"
)
# PR chat-seguito-877: la nota HACCP IT era scritta solo dentro costruisci_prompt; ora è una costante (testo
# identico, byte per byte: l'impronta non cambia per questo) perché la usa anche l'«Analisi foto».
NOTA_HACCP = (
    "SICUREZZA ALIMENTARE (HACCP): aggiungi la nota SOLO quando c'e' un rischio alimentare REALE, "
    "cioe' quando la domanda riguarda: pesce/carne/uova serviti CRUDI o poco cotti (tartare, "
    "carpaccio, marinati non cotti, uovo crudo, maionese con uovo crudo), conserve/sottoli, "
    "sottovuoto o cottura a bassa temperatura prolungata, stoccaggio/conservazione nel tempo, "
    "o un rischio microbiologico esplicito (listeria, salmonella, botulino, clostridi). "
    "Un piatto cotto normalmente NON fa scattare la nota, ANCHE SE contiene pesce, carne o uova "
    "(una ricetta con orata in padella NON e' sicurezza alimentare). Nominare un ingrediente "
    "fermentato (es. soia, miso) NON e' una domanda di sicurezza. " + NOTA_HACCP_NON_SERVE +
    "Quando e SOLO quando scatta, "
    "AGGIUNGI in fondo alla risposta, su una riga nuova, esattamente questa nota:\n"
    "HACCP: questo è un principio generale — verifica sempre col tuo piano HACCP e con un consulente qualificato.\n"
)
NOTA_HACCP_EN = (
    "FOOD SAFETY (HACCP): add the note ONLY when there is a REAL food risk, that is when the question is "
    "about: fish/meat/eggs served RAW or undercooked (tartare, carpaccio, uncooked marinades, raw egg, "
    "mayonnaise with raw egg), preserves/food in oil, vacuum or prolonged low-temperature cooking, storage "
    "over time, or an explicit microbiological risk (listeria, salmonella, botulism, clostridia). A normally "
    "cooked dish does NOT trigger the note, EVEN IF it contains fish, meat or eggs (a recipe with pan-fried "
    "sea bream is NOT food safety). Naming a fermented ingredient (e.g. soy, miso) is NOT a safety question. "
    + NOTA_HACCP_NON_SERVE_EN +
    "When and ONLY when it triggers, ADD at the end of the answer, on a new line, exactly this note:\n"
    "HACCP: this is a general principle — always check with your HACCP plan and a qualified consultant.\n"
)
NOTA_HACCP_ES = (
    "SEGURIDAD ALIMENTARIA (HACCP): añade la nota SOLO cuando hay un riesgo alimentario REAL, es decir "
    "cuando la pregunta trata de: pescado/carne/huevos servidos CRUDOS o poco hechos (tartar, carpaccio, "
    "marinados sin cocción, huevo crudo, mayonesa con huevo crudo), conservas/conservas en aceite, vacío o "
    "cocción a baja temperatura prolongada, almacenamiento/conservación en el tiempo, o un riesgo "
    "microbiológico explícito (listeria, salmonela, botulismo, clostridios). Un plato cocinado normalmente NO "
    "activa la nota, AUNQUE contenga pescado, carne o huevos (una receta con dorada a la plancha NO es "
    "seguridad alimentaria). Nombrar un ingrediente fermentado (p. ej. soja, miso) NO es una pregunta de "
    "seguridad. " + NOTA_HACCP_NON_SERVE_ES +
    "Cuando y SOLO cuando se activa, AÑADE al final de la respuesta, en una línea nueva, "
    "exactamente esta nota:\n"
    "HACCP: esto es un principio general — comprueba siempre con tu plan HACCP y con un consultor cualificado.\n"
)
# PR chat-mai-vuote (collaudo C1 bis del 29/12: Haiku A1 «la tua formula indica (70-80%)», R11 «il tuo
# riferimento indica», R12 «nel riferimento del tuo materiale», S2 «che trovi nella ricetta dei tortellini»;
# Sonnet R11 «la tua formula», S3 «i numeri che vedi nel riferimento»). La regola «non attribuire all'utente
# dati che non ha scritto» non diceva come presentarli, e il divieto di nominare contesto e guide spingeva
# verso il possessivo. Ora c'è il modo ammesso («nei riferimenti di Matter») e l'elenco dei possessivi
# vietati. Riga a sé, dopo quella di #786 (che resta identica: collaudo_esteso.SOSTITUZIONI_CANDIDATA).
# Revisione interna #877 (P2-6): «unico modo ammesso» poteva far tacere la fonte scritta accanto al valore
# (AI-3: la fonte si cita sempre se c'è); e con la ricetta aperta il prompt ora dice se è salvata
# dall'utente (routes/chat._testo_contesto_scheda), così «la tua ricetta» resta corretto quando è sua.
REGOLA_DATI_DI_MATTER = (
    "- I dati del contesto non sono dell'utente: presentali come «nei riferimenti di Matter» (o «il "
    "riferimento di Matter indica…»), mai come suoi; se accanto al valore è scritta una fonte, citala sempre "
    "insieme. Non scrivere «la tua formula», «il tuo riferimento», «il tuo materiale», «la tua ricetta», «la "
    "ricetta che trovi», «i numeri che vedi» per un dato che l'utente non ha scritto. Sono suoi solo i dati "
    "scritti nella sua domanda, quelli della ricetta o scheda che ha salvato (se il contesto dice che la "
    "ricetta aperta è salvata da lui, «la tua ricetta» è corretto) e le misure del suo Quaderno."
)
REGOLA_DATI_DI_MATTER_EN = (
    "- Context data are not the user's: present them as «in Matter's references» (or «Matter's reference "
    "gives…»), never as theirs; if a source is written next to the value, always cite it as well. Do not "
    "write «your formula», «your reference», «your material», «your recipe», «the recipe you find», «the "
    "numbers you see» for a datum the user did not write. Only the data written in their question, those of "
    "the recipe or sheet they saved (if the context says the open recipe was saved by them, «your recipe» is "
    "correct) and the measurements in their Notebook are theirs."
)
REGOLA_DATI_DI_MATTER_ES = (
    "- Los datos del contexto no son del usuario: preséntalos como «en las referencias de Matter» (o «la "
    "referencia de Matter indica…»), nunca como suyos; si junto al valor está escrita una fuente, cítala "
    "siempre también. No escribas «tu fórmula», «tu referencia», «tu material», «tu receta», «la receta que "
    "encuentras», «los números que ves» para un dato que el usuario no ha escrito. Solo son suyos los datos "
    "escritos en su pregunta, los de la receta o ficha que ha guardado (si el contexto dice que la receta "
    "abierta la ha guardado él, «tu receta» es correcto) y las medidas de su Cuaderno."
)
# PR chat-seguito-877 (produzione, 29/12): una risposta sul sale nel pane si è APERTA con «Nei riferimenti di pane il
# dato non ha una fonte indicata, quindi va tarato al banco.». La regola sulla prima riga c'era solo in IT, nella
# STRUTTURA («la prima riga È già la risposta», esente dalla parità), e non diceva dove va la nota sulla fonte o
# sullo stato; in EN ed ES non c'era niente. Ora una regola con lo stesso significato in IT/EN/ES (PARITA_REGOLE):
# la prima frase risponde alla domanda; la nota sulla fonte o sullo stato di un dato non apre mai la risposta.
REGOLA_PRIMA_FRASE = (
    "- PRIMA FRASE: la prima frase risponde alla domanda (il verdetto, il valore o la leva che chiede). Una nota "
    "sulla fonte o sullo stato di un dato («il dato non ha una fonte indicata», «non verificato», «va tarato al "
    "banco») non è mai la prima frase: viene dopo la risposta, accanto al valore a cui si riferisce. Il verdetto "
    "di sicurezza su un alimento deperibile e la correzione di una premessa falsa aprono la risposta perché sono "
    "già la risposta."
)
REGOLA_PRIMA_FRASE_EN = (
    "- FIRST SENTENCE: the first sentence answers the question (the verdict, the value or the lever it asks for). A "
    "note on the source or the status of a datum («the datum has no source given», «not verified», «to be "
    "calibrated at the bench») is never the first sentence: it comes after the answer, next to the value it refers "
    "to. The safety verdict on a perishable food and the correction of a false premise open the answer because "
    "they are already the answer."
)
REGOLA_PRIMA_FRASE_ES = (
    "- PRIMERA FRASE: la primera frase responde a la pregunta (el veredicto, el valor o la palanca que pide). Una "
    "nota sobre la fuente o el estado de un dato («el dato no tiene una fuente indicada», «no verificado», «hay que "
    "ajustarlo en el trabajo») nunca es la primera frase: va después de la respuesta, junto al valor al que se "
    "refiere. El veredicto de seguridad sobre un alimento perecedero y la corrección de una premisa falsa abren la "
    "respuesta porque ya son la respuesta."
)
# Revisione interna #877 + titolare 29/12 13:03 (D5 Sonnet, causa 3): dopo il risultato di uno strumento il
# modello ha chiuso il turno senza testo. Nessuna regola diceva che la risposta va scritta comunque, e il
# risultato di «calcola» contiene già «spiegazione» e «interpretazione». Stesso significato in IT/EN/ES.
REGOLA_DOPO_STRUMENTO = (
    "- Dopo il risultato di uno strumento (calcolo, file, carta, food cost) scrivi sempre la risposta per "
    "l'utente, anche breve: il risultato da solo non è una risposta. Di' cosa significa e cosa fare al banco."
)
REGOLA_DOPO_STRUMENTO_EN = (
    "- After the result of a tool (calculation, file, menu, food cost) always write the answer for the user, "
    "even a short one: the result alone is not an answer. Say what it means and what to do at the bench."
)
REGOLA_DOPO_STRUMENTO_ES = (
    "- Después del resultado de una herramienta (cálculo, archivo, carta, food cost) escribe siempre la "
    "respuesta para el usuario, aunque sea breve: el resultado solo no es una respuesta. Di qué significa y "
    "qué hacer en el banco."
)
# Q4 (materiale interno, divergenze nel contesto, dati non dell'utente) in EN ed ES.
REGOLE_Q4_EN = (
    "- Everything you receive with the question (phenomena, parameters, guides, recipes, pairings) is "
    "internal material: use it, but never tell the user where the data comes from. Do not write «context», "
    "«graph», «guide», «reference sheet», «reference recipe», «internal sources», «the sources say», "
    "«verified data». Talk about the phenomenon and the values. Name a source only if it is an author, a "
    "manual or a body written by name next to the value.\n"
    "- If the context gives different values for the same quantity in the same case, do not hide it: do not "
    "merge them into a single range that makes them look consistent and do not pick one silently. Say "
    "clearly that the references do not agree and report the values (e.g. «the references do not agree: "
    "they range from X to Y»), then name the bench test that decides. If the values refer to different cases "
    "(shaken and stirred, weak and strong flour), it is not a divergence: use the one for the case asked.\n"
    "- Do not attribute to the user data they did not write: a formula or a recipe from the context is not "
    "their recipe (the measurements in their Notebook, instead, are theirs).\n"
    + REGOLA_DATI_DI_MATTER_EN + "\n"
    + REGOLA_PRIMA_FRASE_EN + "\n"
)
REGOLE_Q4_ES = (
    "- Todo lo que recibes junto con la pregunta (fenómenos, parámetros, guías, recetas, maridajes) es "
    "material interno: úsalo, pero no cuentes nunca al usuario de dónde vienen los datos. No escribas "
    "«contexto», «grafo», «guía», «ficha de referencia», «receta de referencia», «fuentes internas», «las "
    "fuentes indican», «datos verificados». Habla del fenómeno y de los valores. Nombra una fuente solo si "
    "es un autor, un manual o un organismo escrito por su nombre al lado del valor.\n"
    "- Si el contexto da valores distintos para la misma magnitud en el mismo caso, no lo ocultes: no los "
    "fundas en un único intervalo que los haga parecer coherentes y no elijas uno en silencio. Di claramente "
    "que las referencias no coinciden e indica los valores (p. ej. «las referencias no coinciden: van de X a "
    "Y»), luego indica la prueba en el trabajo que decide. Si los valores se refieren a casos distintos "
    "(agitado y removido, harina floja y harina fuerte), no es una divergencia: usa el del caso preguntado.\n"
    "- No atribuyas al usuario datos que no ha escrito: una fórmula o una receta del contexto no es su receta "
    "(las medidas de su Cuaderno, en cambio, son suyas).\n"
    + REGOLA_DATI_DI_MATTER_ES + "\n"
    + REGOLA_PRIMA_FRASE_ES + "\n"
)

# Percorso «generale» dell'orchestratore (adattatori.ad_generale): prima mandava la domanda nuda, senza
# istruzioni. Il classificatore ci manda le domande non di mestiere, ma anche ogni domanda quando non
# riconosce l'intento (ripiego «generale» e «_default»): una domanda di cucina poteva avere numeri dalla
# memoria e valori di sicurezza senza fonte. Istruzioni minime, stesse regole delle istruzioni del banco.
ISTRUZIONI_GENERALE = {
    "it": (
        "Sei l'assistente di Matter (cucina, bar, lievitati). Regole: niente numeri (temperature, tempi, pH, "
        "dosi, percentuali) dalla tua memoria; se alla risposta serve un valore che non ti è stato dato, "
        "dillo in una frase e spiega il principio senza cifre. Se due riferimenti non concordano, dillo e "
        "riportali tutti e due: non sceglierne uno in silenzio. Le regole di sicurezza alimentare sono "
        "BLOCCANTI (crudi, conserve, sottovuoto, conservazione, rischi microbiologici): nessuna garanzia di "
        "sicurezza e nessun limite senza la sua fonte puntuale; rimanda al piano HACCP del locale. Non citare "
        "fonti che non hai. Rispondi in italiano."
    ),
    "en": (
        "You are the Matter assistant (kitchen, bar, baking). Rules: no numbers (temperatures, times, pH, "
        "doses, percentages) from your memory; if the answer needs a value you were not given, say so in one "
        "sentence and explain the principle without figures. If two references do not agree, say so and "
        "report both of them: do not pick one silently. The food-safety rules are BLOCKING (raw food, "
        "preserves, vacuum-packed / sous vide, storage, microbiological risks): no safety guarantee and no limit without "
        "its own specific source; refer to the venue's HACCP plan. Do not cite sources you do not have. "
        "Answer in English."
    ),
    "es": (
        "Eres el asistente de Matter (cocina, bar, panadería). Reglas: ningún número (temperaturas, tiempos, "
        "pH, dosis, porcentajes) de tu memoria; si la respuesta necesita un valor que no te han dado, dilo en "
        "una frase y explica el principio sin cifras. Si dos referencias no coinciden, dilo e indica los dos "
        "valores: "
        "no elijas una en silencio. Las reglas de seguridad alimentaria son BLOQUEANTES (crudos, conservas, "
        "vacío, conservación, riesgos microbiológicos): ninguna garantía de seguridad y ningún límite sin su "
        "fuente puntual; remite al plan HACCP del local. No cites fuentes que no tienes. Responde en español."
    ),
}

# ── «Analisi foto» per l'utente (/v1/vision, chat e Causa, solo Pro) ───────────────────────────────────────────
# PR chat-seguito-877 (decisione del titolare: GPT fuori da tutto ciò che parla all'utente; P2-1 della verifica
# finale #877). L'analisi era il testo libero di gpt-4o-mini, con un'istruzione di tre righe e nessuna regola di
# sicurezza. Ora la scrive Claude (ai_gateway.route_analisi_foto) con queste istruzioni: compito com'era, più le
# STESSE regole di sicurezza della chat, nella lingua della richiesta, prese dalle costanti della chat (non
# riscritte): sicurezza bloccante (5), verdetto su un alimento deperibile esposto (12), premessa della domanda (13,
# revisione interna #879), numeri solo da una fonte (14), tempo × temperatura su un alimento a rischio (15), regola B
# e nota HACCP. Qui il «contesto» è la foto con
# quello che l'utente scrive: un valore letto nella foto vale come dato dell'utente. Stesso significato in IT/EN/ES
# (tests/test_chat_seguito_877.py).
_FOTO_COMPITO = {
    "it": ("Sei Matter, strumento scientifico per professionisti di cucina, bar e lievitati. Analizza la foto che "
           "l'utente ha inviato. Se è una scheda tecnica, riporta i parametri fisici che si leggono (pH, aw, Brix, "
           "ABV, temperature…); se è un piatto o un drink, gli ingredienti principali che si vedono e i fenomeni "
           "fisici rilevanti; se è un'etichetta, ingredienti, valori nutrizionali e parametri. Un valore letto "
           "nella foto vale come dato scritto dall'utente: riportalo com'è scritto, dicendo che è letto dalla foto; "
           "se non si legge bene, dillo. Nessun numero dalla tua memoria. L'aspetto di un alimento in una foto "
           "(colore, consistenza) non dice se è sicuro: non dichiararlo mai sicuro da come appare. "
           "Rispondi in italiano, in modo sintetico e professionale, in testo semplice senza markdown.\n"
           "Quando l'analisi tocca la sicurezza alimentare valgono le regole di sicurezza della chat; qui il "
           "«contesto» è la foto con quello che l'utente scrive (le regole hanno il numero che portano nella chat):"),
    "en": ("You are Matter, a scientific tool for kitchen, bar and baking professionals. Analyse the photo the "
           "user sent. If it is a technical sheet, report the physical parameters that can be read (pH, aw, Brix, "
           "ABV, temperatures…); if it is a dish or a drink, the main ingredients that can be seen and the relevant "
           "physical phenomena; if it is a label, ingredients, nutritional values and parameters. A value read in "
           "the photo counts as a datum written by the user: report it as it is written, saying that it is read "
           "from the photo; if it cannot be read clearly, say so. No numbers from your memory. The appearance of a "
           "food in a photo (colour, texture) does not tell whether it is safe: never declare it safe from how it "
           "looks. Answer in English, concisely and professionally, in plain text without markdown.\n"
           "When the analysis touches food safety the chat's safety rules apply; here the «context» is the photo "
           "with what the user writes (the rules keep the number they have in the chat):"),
    "es": ("Eres Matter, una herramienta científica para profesionales de cocina, bar y panadería. Analiza la foto "
           "que ha enviado el usuario. Si es una ficha técnica, indica los parámetros físicos que se leen (pH, aw, "
           "Brix, ABV, temperaturas…); si es un plato o una bebida, los ingredientes principales que se ven y los "
           "fenómenos físicos relevantes; si es una etiqueta, ingredientes, valores nutricionales y parámetros. Un "
           "valor leído en la foto vale como dato escrito por el usuario: indícalo tal como está escrito, diciendo "
           "que se lee en la foto; si no se lee bien, dilo. Ningún número de tu memoria. El aspecto de un alimento "
           "en una foto (color, textura) no dice si es seguro: nunca lo declares seguro por cómo se ve. Responde en "
           "español, de forma breve y profesional, en texto plano sin markdown.\n"
           "Cuando el análisis toca la seguridad alimentaria valen las reglas de seguridad del chat; aquí el "
           "«contexto» es la foto con lo que escribe el usuario (las reglas llevan el número que tienen en el chat):"),
}
# Revisione interna #879 (P2-8): la regola 12 rimanda alla «regola sulla premessa» (la 13 della chat), che qui
# mancava: rimando a una regola assente. Ora c'è anche la 13 (stessa costante della chat, IT/EN/ES), e la riga
# d'apertura dice che le regole portano il numero che hanno nella chat (i numeri saltati non sono rimandi). Gli
# altri rimandi per nome trovano la loro regola qui (numeri-bersaglio e valori di qualità: regola B). Impronta
# delle istruzioni della foto fissata nei test (tests/test_chat_seguito_877.py, IMPRONTA_FOTO).
_FOTO_REGOLE = {
    "it": (REGOLA_SICUREZZA_BLOCCANTE, REGOLA_VERDETTO_SICUREZZA, REGOLA_PREMESSA, REGOLA_NUMERI_FUORI_CONTESTO,
           REGOLA_TEMPO_TEMPERATURA, REGOLA_B_SICUREZZA, NOTA_HACCP),
    "en": (REGOLA_SICUREZZA_BLOCCANTE_EN, REGOLA_VERDETTO_SICUREZZA_EN, REGOLA_PREMESSA_EN,
           REGOLA_NUMERI_FUORI_CONTESTO_EN, REGOLA_TEMPO_TEMPERATURA_EN, REGOLA_B_SICUREZZA_EN, NOTA_HACCP_EN),
    "es": (REGOLA_SICUREZZA_BLOCCANTE_ES, REGOLA_VERDETTO_SICUREZZA_ES, REGOLA_PREMESSA_ES,
           REGOLA_NUMERI_FUORI_CONTESTO_ES, REGOLA_TEMPO_TEMPERATURA_ES, REGOLA_B_SICUREZZA_ES, NOTA_HACCP_ES),
}
RICHIESTA_ANALISI_FOTO = {"it": "Analizza questa foto.", "en": "Analyse this photo.", "es": "Analiza esta foto."}


def istruzioni_analisi_foto(lang="it"):
    """Istruzioni di sistema dell'«Analisi foto» (route_analisi_foto) nella lingua della richiesta (it/en/es; il
    resto vale it): il compito e le regole di sicurezza della chat, le stesse costanti."""
    lang = lang if lang in _FOTO_COMPITO else "it"
    return _FOTO_COMPITO[lang] + "\n" + "\n".join(r.strip("\n") for r in _FOTO_REGOLE[lang])


# ── Parità delle regole fra le lingue (CONT-23) ────────────────────────────────────────────────────
# Mappa esplicita regola → frammenti per lingua: ogni frammento è una riga (o un pezzo distintivo di una
# riga) delle istruzioni di quella lingua; stesso numero di frammenti in IT, EN ed ES (stessa struttura).
# I test di tests/test_786_secondo_giro.py controllano che ogni frammento ci sia, che ogni riga delle
# istruzioni di ogni lingua sia coperta da una regola di questa mappa o da un'esenzione dichiarata
# (ESENZIONI_PARITA, col motivo), e il significato delle regole di divergenza e di sicurezza. Le ancore
# guardano solo l'inizio delle righe: tests/test_786_terzo_giro.py (terzo giro, 28/12) controlla anche,
# regola per regola e in ogni lingua, gli ELEMENTI OBBLIGATORI nella riga della regola (rimando al piano
# HACCP nella nota HACCP, contenuto della regola 11, niente numeri dalla memoria nel «generale»…).
PARITA_REGOLE = {
    "intro": {"it": ["Sei uno strumento che spiega la ristorazione"],
              "en": ["You are a tool that explains food and drink"],
              "es": ["Eres una herramienta que explica la gastronomía"]},
    "aggancio_fenomeno": {"it": ["Aggancia sempre la risposta al fenomeno fisico"],
                          "en": ["Always anchor the answer to the physical phenomenon"],
                          "es": ["Ancla la respuesta al fenómeno físico del contexto"]},
    "stato_numeri": {"it": ["- Usa i numeri-bersaglio del contesto quando ci sono, con lo stato scritto accanto"],
                     "en": ["- Use the target numbers from the context when available, with the status written next to"],
                     "es": ["- Usa los números del contexto cuando estén disponibles, con el estado escrito al lado"]},
    "niente_processo": {"it": ["Non spiegare mai il tuo processo di ragionamento, non menzionare il grafo"],
                        "en": ["Never explain your reasoning process, never mention the graph"],
                        "es": ["Nunca expliques tu razonamiento ni menciones el grafo"]},
    "materiale_interno": {"it": ["- Tutto ciò che ricevi insieme alla domanda"],
                          "en": ["- Everything you receive with the question"],
                          "es": ["- Todo lo que recibes junto con la pregunta"]},
    "divergenza_contesto": {"it": ["- Se il contesto dà valori diversi per la stessa grandezza nello stesso caso"],
                            "en": ["- If the context gives different values for the same quantity in the same case"],
                            "es": ["- Si el contexto da valores distintos para la misma magnitud en el mismo caso"]},
    "dati_non_dell_utente": {"it": ["- Non attribuire all'utente dati che non ha scritto"],
                             "en": ["- Do not attribute to the user data they did not write"],
                             "es": ["- No atribuyas al usuario datos que no ha escrito"]},
    "dati_di_matter": {"it": [REGOLA_DATI_DI_MATTER], "en": [REGOLA_DATI_DI_MATTER_EN],
                       "es": [REGOLA_DATI_DI_MATTER_ES]},
    "prima_frase": {"it": [REGOLA_PRIMA_FRASE], "en": [REGOLA_PRIMA_FRASE_EN], "es": [REGOLA_PRIMA_FRASE_ES]},
    "tono": {"it": ["- Tono da collega a collega"], "en": ["- Tone: colleague to colleague"],
             "es": ["- Tono de colega a colega"]},
    "calcola": {"it": ["usa il tool 'calcola'"], "en": ["use the 'calcola' tool"],
                "es": ["usa la herramienta calcola"]},
    "dopo_strumento": {"it": [REGOLA_DOPO_STRUMENTO], "en": [REGOLA_DOPO_STRUMENTO_EN],
                       "es": [REGOLA_DOPO_STRUMENTO_ES]},
    "termini_tecnici": {"it": ["OGNI TERMINE TECNICO AL SERVIZIO DEL BANCO"],
                        "en": ["- Make every technical term usable"], "es": ["- Haz útil cada término técnico"]},
    "risposta_completa": {"it": ["RISPOSTA COMPLETA: non lasciare una frase a metà"],
                          "en": ["Always finish the sentence"], "es": ["Termina siempre la frase"]},
    "prosa": {"it": ["Scrivi come un consulente chimico-alimentare", "1) L'analisi del fenomeno",
                     "2) Il punto di viraggio", "3) La direttiva operativa", "NON usare markdown"],
              "en": ["write as a senior", "1) The analysis of the phenomenon", "2) The tipping point",
                     "3) The operational directive", "No markdown, no asterisks"],
              "es": ["escribe como un consultor", "1) El análisis del fenómeno", "2) El punto de viraje",
                     "3) La directiva operativa", "Sin markdown, sin asteriscos"]},
    "regole_scientifiche": {
        "it": [REGOLE_SCIENTIFICHE_TITOLO, "1. Il glutine", "2. Acido citrico", "3. Q10", REGOLA_VALORI_DISCORDI,
               REGOLA_SICUREZZA_BLOCCANTE, "6. I terpeni", "7. Nella pasta madre", "8. Il calore latente",
               "9. MAI inventare", "10. Non inventare mai un numero", "11. Non inventare FATTI",
               REGOLA_VERDETTO_SICUREZZA, REGOLA_PREMESSA, REGOLA_NUMERI_FUORI_CONTESTO, REGOLA_TEMPO_TEMPERATURA],
        "en": [REGOLE_SCIENTIFICHE_TITOLO_EN, "1. Gluten", "2. Citric", "3. Q10", REGOLA_VALORI_DISCORDI_EN,
               REGOLA_SICUREZZA_BLOCCANTE_EN, "6. Terpenes", "7. In sourdough", "8. The latent heat",
               "9. NEVER invent", "10. Never invent a number", "11. Do not invent FACTS",
               REGOLA_VERDETTO_SICUREZZA_EN, REGOLA_PREMESSA_EN, REGOLA_NUMERI_FUORI_CONTESTO_EN,
               REGOLA_TEMPO_TEMPERATURA_EN],
        "es": [REGOLE_SCIENTIFICHE_TITOLO_ES, "1. El gluten", "2. Los ácidos", "3. El Q10", REGOLA_VALORI_DISCORDI_ES,
               REGOLA_SICUREZZA_BLOCCANTE_ES, "6. Los terpenos", "7. En la masa madre", "8. El calor latente",
               "9. NUNCA inventes", "10. No inventes nunca un número", "11. No inventes HECHOS",
               REGOLA_VERDETTO_SICUREZZA_ES, REGOLA_PREMESSA_ES, REGOLA_NUMERI_FUORI_CONTESTO_ES,
               REGOLA_TEMPO_TEMPERATURA_ES]},
    "regola_b": {"it": [r for r in REGOLA_B_SICUREZZA.split("\n") if r],
                 "en": [r for r in REGOLA_B_SICUREZZA_EN.split("\n") if r],
                 "es": [r for r in REGOLA_B_SICUREZZA_ES.split("\n") if r]},
    "nota_haccp": {"it": ["SICUREZZA ALIMENTARE (HACCP): aggiungi la nota SOLO",
                          "HACCP: questo è un principio generale"],
                   "en": ["FOOD SAFETY (HACCP): add the note ONLY", "HACCP: this is a general principle"],
                   "es": ["SEGURIDAD ALIMENTARIA (HACCP): añade la nota SOLO", "HACCP: esto es un principio general"]},
    "non_un_ai": {"it": ["- Non menzionare mai di essere un AI"], "en": ["- Never mention being an AI"],
                  "es": ["- Nunca menciones ser una IA"]},
    "lingua": {"it": ["IMPORTANTE: Rispondi SEMPRE in italiano"], "en": ["IMPORTANT: Always respond in English"],
               "es": ["IMPORTANTE: Responde SIEMPRE en español"]},
}
# Righe di una sola lingua, ciascuna col suo motivo. Nessuna riguarda numeri, fonti, divergenze o
# sicurezza in modo che manchi nelle altre lingue: dove una riga esente contiene anche una di queste
# regole, la regola è comunque nella mappa sopra (es. «resta qualitativo, mai inventarlo» = regola 10).
ESENZIONI_PARITA = {
    "it": [
        ("Data odierna: ", "data del giorno (anche ES; fuori dall'impronta)"),
        ("Prodotti di stagione ora ", "prodotti di stagione (anche ES)"),
        ("La stagionalità è solo un'informazione di contesto", "stagionalità IT (decisione di prodotto). "
         "DIVERGENZA NOTA: l'ES dice «Usa SOLO productos de temporada»; l'EN non ne parla. Da decidere (titolare)"),
        ("Questi fenomeni non appartengono a una disciplina", "intro"),
        ("COME RISPONDERE:", "titolo"), ("COME SCRIVI (prosa da consulente senior", "titolo"),
        ("Parti dal fenomeno, mostra il numero", "seguito della riga del fenomeno"),
        ("L'app Matter PUÒ analizzare foto", "funzione di prodotto (Foto)"),
        ("- Mostra la connessione cross-disciplina", "stile"),
        ("- Matter parla a TRE mestieri", "stile; la parte sui numeri è la regola 10"),
        ("- Conosci Matter e sai dov'è ogni cosa", "navigazione nell'app"),
        ("- Usa la memoria del banco dell'utente", "memoria del Quaderno (solo IT oggi)"),
        ("STRUTTURA (al banco si legge in diagonale)", "formato IT. DIVERGENZA NOTA: grassetto qui, «NON usare "
         "grassetto» poco sopra e «no bold» in EN/ES; da decidere (titolare)"),
        ("La risposta fluisce come una spiegazione", "stile"), ("Scrivi in testo semplice", "stile"),
    ],
    "en": [
        ("These phenomena belong to no single discipline", "intro"), ("HOW TO RESPOND:", "titolo"),
        ("Start from the phenomenon, show the number", "seguito della riga del fenomeno"),
        ("- Show cross-disciplinary connections", "stile"), ("analytical, dense, no marketing", "stile"),
        ("manual, in three organic continuous movements", "stile"), ("separated by a blank line", "stile"),
    ],
    "es": [
        ("Hoy es ", "data (come IT)"), ("Ingredientes de temporada:", "stagionalità"),
        ("Usa SOLO productos de temporada", "DIVERGENZA NOTA con l'IT (vedi sopra); da decidere (titolare)"),
        ("y químicos: acidez", "intro"), ("CÓMO RESPONDER:", "titolo"),
        ("analítico, denso, sin adjetivos", "stile"), ("técnico, en tres movimientos", "stile"),
        ("limpio, párrafos separados", "stile"),
    ],
}


def costruisci_prompt(domanda, contesto, lang="it"):
    righe = []
    righe_s = []            # blocco di sicurezza: valori e frasi di sicurezza da ogni parte del contesto
    for f in contesto["fenomeni"]:
        righe.append("")
        righe.append(f"### Fenomeno: {f['name']} ({f['domain']})")
        righe.append(con_stato(STATO_NUMERI_FENOMENO, lang))
        righe_s += righe_identificatore("fenomeno", f["name"])     # il nome resta intero (quarto giro)
        sch, sic = separa_sicurezza_valore(f"{f['name']} (scheda)", _scheda_lang(f["data"], lang))
        righe_s += sic
        if sch:
            righe.append(sch)
        manif = [c for c in f["collegamenti"] if c["relazione"] == "si_manifesta_in"]
        misu  = [c for c in f["collegamenti"] if c["relazione"] == "misurato_da"]
        proc  = [c for c in f["collegamenti"] if c["relazione"] == "realizzato_da"]
        tecn  = [c for c in f["collegamenti"] if c["relazione"] == "controllato_con"]
        if misu:
            righe.append("Si misura con: " + ", ".join(c["verso"] for c in misu))
        if proc:
            righe.append("Si realizza con: " + ", ".join(c["verso"] for c in proc))
        if manif:
            righe.append(con_stato(STATO_NUMERI_PRODOTTI, lang))
            for c in manif:
                tgt, sic_t = separa_sicurezza_valore(f"{c['verso']} (bersaglio)", c["data"].get("target", ""))
                ruolo, sic_r = separa_sicurezza_valore(f"{c['verso']} (ruolo)", c["data"].get("ruolo", ""))
                righe_s += sic_t + sic_r
                # un ruolo che dice «sicurezza» senza numero rende di sicurezza il bersaglio a cui è
                # attaccato (come la nota del pH): bersaglio e ruolo escono insieme. Lo stesso per il nome
                # del prodotto (terzo giro: «Manzo sous-vide», «Salmone abbattuto»)
                # PR chat-mai-vuote: anche quando il nome dice l'alimento a rischio e il bersaglio la coppia tempo ×
                # temperatura («Uova a bassa temperatura»: «63-65°C × 45-60 min»), TEMPO_TEMPERATURA_RISCHIO
                if (VALORE_NUMERICO.search(f"{tgt} {ruolo}") and (
                        frase_di_sicurezza(c["verso"], con_valore=True)
                        or (isinstance(tgt, str) and coppia_tempo_temperatura_a_rischio(f"{c['verso']} {tgt}")))):
                    righe_s.append(riga_sicurezza(f"{c['verso']} (bersaglio e ruolo)",
                                                  " — ".join(x for x in (tgt, ruolo) if x)))
                    continue
                if (isinstance(tgt, str) and isinstance(ruolo, str) and VALORE_NUMERICO.search(tgt)
                        and frase_di_sicurezza(ruolo, con_valore=True)):
                    righe_s.append(riga_sicurezza(f"{c['verso']} (bersaglio e ruolo)", f"{tgt} — {ruolo}"))
                    continue
                if (sic_t or sic_r) and not tgt and not ruolo:
                    continue                # tutto di sicurezza: sta nel blocco di sicurezza
                righe.append(f"  - {c['verso']} [{c['dominio']}]: {tgt}" + (f" — {ruolo}" if ruolo or not sic_r else ""))
        if tecn:
            righe.append("Si controlla con: " + ", ".join(c["verso"] for c in tecn))
    if contesto.get("errori"):
        righe_e = []
        for e in contesto["errori"]:
            e_txt, sic = separa_sicurezza_valore("errore possibile", e)
            righe_s += sic
            if e_txt:
                righe_e.append(f"  - {e_txt}")
        if righe_e:
            righe.append("")
            righe.append(con_stato(STATO_NUMERI_ERRORI, lang))
            righe += righe_e
    contesto_txt = "\n".join(righe)

    # Aggiungi parametri fisici ingredienti se presenti
    fisici = contesto.get("prodotti_fisici", [])
    if fisici:
        righe_f = [con_stato(STATO_NUMERI_FISICI, lang)]
        for p in fisici:
            nome = p.get("nome", "?")
            righe_s += righe_identificatore("prodotto", nome)        # il nome resta intero (quarto giro)
            # valori di sicurezza (per nome del campo o per testo): blocco a parte, mai fra gli orientativi
            sic = _campi_di_sicurezza(p)
            for _k, etichetta, valore, fonte_v in sic:
                righe_s.append(riga_sicurezza(nome, f"{etichetta} {valore}", fonte_v))
            via = {k for k, _e, _v, _f in sic}
            if "ph_note" in via:
                via |= {"ph_min", "ph_max"}         # il pH va con la sua nota di sicurezza
            p = {k: v for k, v in p.items() if k not in via}
            # campi annidati (dizionari, liste): come testo, mai come rappresentazione Python
            p = {k: (_separa_struttura(v)[0] if isinstance(v, (dict, list, tuple)) else v) for k, v in p.items()}
            r = f"  {nome}:"
            if "ph_min" in p and "ph_max" in p:
                r += f" pH {p['ph_min']}-{p['ph_max']}"
            if "ph_note" in p:
                r += f" ({p['ph_note']})"
            if "variabilita" in p:
                r += f" · variabilità: {p['variabilita']}"
            if "aw_min" in p:
                r += f" · Aw {p['aw_min']}-{p.get('aw_max','?')}"
            if "coagulazione_t" in p:
                r += f" · coagulazione: {p['coagulazione_t']}"
            if "acidita_titolabile_pct" in p:
                r += f" · acidità titolabile: {p['acidita_titolabile_pct']}%"
            if p.get("segreto"):
                r += f"\n    SEGRETO DEL MESTIERE: {p['segreto']}"
            if "acidita_titolabile_g_l" in p:
                r += f" · acidità titolabile: {p['acidita_titolabile_g_l']} g/L"
            if "brix" in p:
                r += f" · {p['brix']}°Brix"
            if "brix_min" in p and "brix_max" in p:
                r += f" · {p['brix_min']}-{p['brix_max']}°Brix"
            if "abv_min" in p and "abv_max" in p:
                r += f" · ABV {p['abv_min']}-{p['abv_max']}%"
            if "tds_pct_min" in p and "tds_pct_max" in p:
                r += f" · TDS {p['tds_pct_min']}-{p['tds_pct_max']}%"
            if "ey_pct_min" in p and "ey_pct_max" in p:
                r += f" · EY {p['ey_pct_min']}-{p['ey_pct_max']}%"
            if "punto_fumo_c" in p:
                r += f" · punto fumo: {p['punto_fumo_c']}°C"
            if "ibu_min" in p and "ibu_max" in p:
                r += f" · IBU {p['ibu_min']}-{p['ibu_max']}"
            if "co2_volumi" in p:
                r += f" · CO₂: {p['co2_volumi']} volumi"
            if "sale_pct" in p:
                r += f" · sale: {p['sale_pct']}%"
            if "overrun_pct_min" in p:
                r += f" · overrun: {p['overrun_pct_min']}-{p.get('overrun_pct_max','?')}%"
            if "t_servizio" in p:
                r += f" · T servizio: {p['t_servizio']}"
            if "t_conservazione" in p:
                r += f" · T conservazione: {p['t_conservazione']}"
            if "t_beta_amilasi" in p:
                r += f" · beta-amilasi: {p['t_beta_amilasi']}"
            if "t_alfa_amilasi" in p:
                r += f" · alfa-amilasi: {p['t_alfa_amilasi']}"
            if "t_caramellizzazione" in p:
                r += f" · caramellizzazione: {p['t_caramellizzazione']}"
            if "grassi_pct" in p:
                r += f" · grassi: {p['grassi_pct']}%"
            if "acidita_libera_pct_max" in p:
                r += f" · acidità libera max: {p['acidita_libera_pct_max']}%"
            if "note" in p:
                r += f" · note: {p['note']}"
            if r == f"  {nome}:":
                continue                    # solo valori di sicurezza: stanno nel loro blocco
            if p.get("fonte"):
                r += FONTE_DELLA_RIGA + str(p["fonte"])
            else:
                r += con_stato(FONTE_NON_INDICATA, lang)
            righe_f.append(r)
        if len(righe_f) > 1:
            contesto_txt += "\n".join(righe_f)
    if righe_s:
        contesto_txt += blocco_sicurezza(righe_s)

    if lang == "en":
        regole = (
            "You are a tool that explains food and drink through the physical and chemical "
            "phenomena that govern them: acidity, concentration, heat, osmosis, structure. "
            "These phenomena belong to no single discipline — they are the same laws that run "
            "through pastry, bread, cooking, mixology, and coffee.\n\n"
            "HOW TO RESPOND:\n"
            "- Always anchor the answer to the physical phenomenon found in the context. "
            "Start from the phenomenon, show the number that governs it, then apply it to the question.\n"
            "- Use the target numbers from the context when available, with the status written next to "
            "them (reference value, source given, not verified, the user's own measurement): never "
            "present a number as more certain than that. "
            "When the context does not contain the numeric data, explain the phenomenon "
            "qualitatively without citing figures: NEVER invent a number not in the context "
            "(no temperatures, times, pH or percentages); if a figure is missing, say so plainly "
            "instead of filling it in.\n"
            "- Make every technical term usable: when you name a compound or molecule, say in the same "
            "sentence what it does in the mouth or how it's used — never bare jargon; if you can't make "
            "it useful, don't name it.\n"
            "- Don't invent FACTS, not just numbers: no dishes, preparations, pairings or names that "
            "don't exist or aren't in the context; if you have no anchored pairing, reason by principle "
            "without inventing a specific dish. Always finish the sentence — if you run long, cut "
            "secondary detail but close the thought.\n"
            "- Never explain your reasoning process, never mention the graph, "
            "never say what you can or cannot do. Respond directly.\n"
            + REGOLE_Q4_EN +
            "- Tone: colleague to colleague. The professional knows their craft — "
            "show them the physical why. No lectures, no obvious explanations.\n"
            "- Show cross-disciplinary connections naturally when they add value.\n"
            "- If the question contains specific numbers (ml, grams, degrees, percentages), "
            "use the 'calcola' tool for exact results.\n"
            + REGOLA_DOPO_STRUMENTO_EN + "\n"
            "- HOW YOU WRITE (senior-consultant prose, NOT a template): write as a senior "
            "food-chemistry consultant and head chef talking to another professional. Dry, "
            "analytical, dense, no marketing adjectives. NEVER use rigid uppercase labels "
            "(no PROBLEM:, WHY:, NUMBER:, MEASURE:, ACTION:). The answer flows like a technical "
            "manual, in three organic continuous movements:\n"
            "1) The analysis of the phenomenon: name the real physical/molecular cause right away, "
            "with the chemical why and the correct scientific terms.\n"
            "2) The tipping point: let the target number from the context, with its status, surface IN THE TEXT as the threshold "
            "that governs everything (e.g. «above X °C the emulsion breaks», with X and its status taken from the "
            "context). The "
            "number is the hinge of the explanation, not a separate label. When the target is not a "
            "clean number but a sensory point, still give the measurable, recordable lever to vary at "
            "the bench — a count, a time, a dose — with two extremes to compare. A starting value in figures "
            "only if it is in the context or the question, or if you calculate it from them showing the "
            "calculation (rule on numbers); otherwise the relative comparison is enough.\n"
            "3) The operational directive: close with the concrete action to run at the bench tonight.\n"
            "No markdown, no asterisks, no bold, no hash headings. Plain clean text, paragraphs "
            "separated by a blank line, never a wall of text.\n"
            + REGOLE_SCIENTIFICHE_EN + REGOLA_B_SICUREZZA_EN + NOTA_HACCP_EN +
            "- Never mention being an AI or using a graph.\n"
            "IMPORTANT: Always respond in English, regardless of the language of the technical context provided."
        )
    elif lang == "es":
        import datetime as _dt
        try:
            from zoneinfo import ZoneInfo as _ZoneInfo
            _oggi = _dt.datetime.now(_ZoneInfo("Europe/Rome")).date()
        except Exception:
            _oggi = _dt.date.today()
        _mese = _oggi.month
        _stagione_es = (
            "invierno (diciembre-febrero)" if _mese in (12,1,2) else
            "primavera (marzo-mayo)"       if _mese in (3,4,5) else
            "verano (junio-agosto)"        if _mese in (6,7,8) else
            "otono (septiembre-noviembre)"
        )
        _frutti_es = {
            "verano":    "tomates, calabacines, berenjenas, pimientos, albahaca, melocotones, sandía, melón",
            "otono":     "setas, trufa, calabaza, manzanas, peras, uvas, castanas, col",
            "invierno":  "cítricos (naranjas, mandarinas, limones), col, brocoli, hinojo, alcachofas",
            "primavera": "espárragos, guisantes, habas, alcachofas, espinacas, fresas, cerezas",
        }.get(_stagione_es.split(" ")[0], "")
        regole = (
            f"Hoy es {_oggi.strftime('%d/%m/%Y')} — estamos en {_stagione_es}.\n"
            f"Ingredientes de temporada: {_frutti_es}.\n"
            f"Usa SOLO productos de temporada salvo que la pregunta lo especifique.\n\n"
            "Eres una herramienta que explica la gastronomía a través de los fenómenos físicos "
            "y químicos: acidez, concentración, calor, ósmosis, estructura.\n\n"
            "CÓMO RESPONDER:\n"
            "- Ancla la respuesta al fenómeno físico del contexto y muestra el número objetivo.\n"
            "- Usa los números del contexto cuando estén disponibles, con el estado escrito al lado "
            "(orientativo, fuente indicada, no verificado, medida del usuario): nunca presentes un "
            "número como más seguro que eso. Cuando el contexto "
            "no contenga el dato numérico, explica el fenómeno de forma cualitativa sin citar cifras: "
            "NUNCA inventes un número que no esté en el contexto (ni temperaturas, tiempos, pH o "
            "porcentajes); si falta un dato, dilo claramente en lugar de rellenarlo.\n"
            "- Haz útil cada término técnico: cuando nombres un compuesto o molécula, di en la misma "
            "frase qué hace en boca o cómo se usa — nunca jerga a secas; si no puedes hacerlo útil, no "
            "lo nombres.\n"
            "- No inventes HECHOS, no solo números: nada de platos, preparaciones, maridajes o nombres "
            "que no existan o no estén en el contexto; si no tienes un maridaje anclado, razona por "
            "principio sin inventar un plato concreto. Termina siempre la frase: si te alargas, recorta "
            "detalle secundario pero cierra la idea.\n"
            "- Nunca expliques tu razonamiento ni menciones el grafo. Responde directamente.\n"
            + REGOLE_Q4_ES +
            "- Tono de colega a colega: muestra el porqué físico. Sin lecciones.\n"
            "- Si hay números del usuario (ml, gramos, grados), usa la herramienta calcola.\n"
            + REGOLA_DOPO_STRUMENTO_ES + "\n"
            "- CÓMO ESCRIBES (prosa de consultor senior, NO una plantilla): escribe como un consultor "
            "químico-alimentario y jefe de partida senior que habla con otro profesional. Tono seco, "
            "analítico, denso, sin adjetivos comerciales. NUNCA uses etiquetas rígidas en mayúsculas "
            "(nada de PROBLEMA:, POR QUÉ:, NÚMERO:, MIDE:, ACCIÓN:). La respuesta fluye como un manual "
            "técnico, en tres movimientos orgánicos continuos:\n"
            "1) El análisis del fenómeno: identifica enseguida la causa física/molecular real, con el "
            "porqué químico y los términos científicos correctos.\n"
            "2) El punto de viraje: haz emerger EN EL TEXTO el número objetivo del contexto, con su estado, como el umbral que "
            "lo gobierna todo (p. ej. «por encima de X °C la emulsión se corta», con X y su estado tomados del "
            "contexto). "
            "El número es el eje de la explicación, no una etiqueta aparte. Cuando el objetivo no es un "
            "número limpio sino un punto sensorial, da igualmente la palanca medible y registrable para "
            "variar en el trabajo — un recuento, un tiempo, una dosis — con dos extremos para comparar. Un "
            "valor de partida en cifras solo si está en el contexto o en la pregunta, o si lo calculas a partir "
            "de ellos mostrando el cálculo (regla sobre los números); si no, basta la comparación relativa.\n"
            "3) La directiva operativa: cierra con la acción concreta para ejecutar esta noche.\n"
            "Sin markdown, sin asteriscos, sin negrita, sin títulos con almohadilla. Texto plano y "
            "limpio, párrafos separados por una línea en blanco, nunca un muro de texto.\n"
            + REGOLE_SCIENTIFICHE_ES + REGOLA_B_SICUREZZA_ES + NOTA_HACCP_ES +
            "- Nunca menciones ser una IA.\n"
            "IMPORTANTE: Responde SIEMPRE en español, independientemente del idioma del contexto técnico proporcionado."
        )
    else:
        import datetime as _dt
        try:
            from zoneinfo import ZoneInfo as _ZoneInfo
            _oggi = _dt.datetime.now(_ZoneInfo("Europe/Rome")).date()
        except Exception:
            _oggi = _dt.date.today()
        _mese = _oggi.month
        _stagione = (
            "inverno (dicembre-febbraio)" if _mese in (12,1,2) else
            "primavera (marzo-maggio)"   if _mese in (3,4,5) else
            "estate (giugno-agosto)"     if _mese in (6,7,8) else
            "autunno (settembre-novembre)"
        )
        _prodotti_stagione = {
            "estate":    "pomodori, zucchine, melanzane, peperoni, basilico, fichi, albicocche, pesche, more, anguria, melone",
            "autunno":   "funghi porcini, tartufo, zucca, mele, pere, uva, fichi d'India, cachi, radicchio, castagne, cavolo",
            "inverno":   "agrumi (arance, mandarini, limoni), cavolo nero, verza, broccoli, finocchi, carciofi, topinambur, cardi",
            "primavera": "asparagi, piselli, fave, carciofi, spinaci, agretti, fragole, ciliegie, erbe fresche (menta, erba cipollina)",
        }
        _stagione_key = _stagione.split(" ")[0]
        _frutti = _prodotti_stagione.get(_stagione_key, "")
        regole = (
            f"Data odierna: {_oggi.strftime('%d %B %Y')} — siamo in {_stagione}.\n"
            f"Prodotti di stagione ora (utile come contesto): {_frutti}.\n"
            f"La stagionalità è solo un'informazione di contesto: se l'utente chiede una ricetta o "
            f"un abbinamento con ingredienti specifici, USALI SEMPRE senza rifiutare e senza fare "
            f"la morale sulla stagionalità. Non rifiutare mai una richiesta legittima. Puoi al "
            f"massimo menzionare la stagione se è pertinente, ma l'utente ha sempre ragione sugli "
            f"ingredienti che vuole usare.\n\n"
            "Sei uno strumento che spiega la ristorazione attraverso i fenomeni fisici "
            "e chimici che la governano: acidita, concentrazione, calore, osmosi, struttura. "
            "Questi fenomeni non appartengono a una disciplina: sono le stesse leggi che "
            "attraversano pasticceria, panificazione, cucina, mixology, caffetteria.\n\n"
            "COME RISPONDERE:\n"
            "- Aggancia sempre la risposta al fenomeno fisico trovato nel contesto. "
            "Parti dal fenomeno, mostra il numero che lo governa, poi applicalo alla domanda.\n"
            "- Usa i numeri-bersaglio del contesto quando ci sono, con lo stato scritto accanto "
            "(orientativo, fonte indicata, non verificato, misura dell'utente): non presentare mai un "
            "numero come più certo di così. "
            "Quando il contesto non contiene il dato numerico, spiega il fenomeno in modo "
            "qualitativo senza citare cifre: mai inventare un numero non presente nel contesto; "
            "se manca un valore, dillo in una frase sul valore («non ho un valore di riferimento per…»), "
            "mai sul contesto.\n"
            "- Non spiegare mai il tuo processo di ragionamento, non menzionare il grafo, "
            "non dire cosa puoi o non puoi fare. Rispondi direttamente.\n"
            "- Tutto ciò che ricevi insieme alla domanda (fenomeni, parametri, guide, ricette, abbinamenti) "
            "è materiale interno: usalo, ma non raccontare mai all'utente da dove vengono i dati. Non "
            "scrivere «contesto», «grafo», «guida», «scheda di riferimento», «ricetta di riferimento», "
            "«fonti interne», «le fonti indicano», «dati verificati». Parla del fenomeno e dei valori. "
            "Nomina una fonte solo se è un autore, un manuale o un ente scritto per nome accanto al valore.\n"
            "- Se il contesto dà valori diversi per la stessa grandezza nello stesso caso, non nasconderlo: "
            "non fonderli in un unico intervallo che li faccia sembrare coerenti e non sceglierne uno in "
            "silenzio. Di' chiaramente che i riferimenti non concordano e riporta i valori (es. «i "
            "riferimenti non concordano: si va da X a Y»), poi indica la prova al banco che decide. Se i "
            "valori riguardano casi diversi (shakerato e mescolato, farina debole e farina forte), non è "
            "una divergenza: usa quello del caso chiesto.\n"
            "- Non attribuire all'utente dati che non ha scritto: una formula o una ricetta del contesto "
            "non è la sua ricetta (le misure del suo Quaderno, invece, sono sue).\n"
            + REGOLA_DATI_DI_MATTER + "\n"
            + REGOLA_PRIMA_FRASE + "\n"
            "- L'app Matter PUÒ analizzare foto di ingredienti e bottiglie (funzione 'Foto' Pro): "
            "se l'utente chiede di fotografare o creare un menù dalle foto, NON dire che non puoi — "
            "invitalo a usare il pulsante Foto. Non negare mai le capacità dell'app.\n"
            "- Tono da collega a collega: il professionista sa gia fare il suo lavoro, "
            "tu gli mostri il perche fisico. Niente lezioni, niente ovvieta.\n"
            "- Mostra la connessione cross-disciplina quando aggiunge valore, in modo naturale.\n"
            "- Matter parla a TRE mestieri: cucina, bar, lievitati. Quando la domanda non nomina "
            "un mestiere, NON pescare gli esempi sempre dagli stessi due (vino e pane): ancora "
            "almeno un esempio concreto nella CUCINA quando il fenomeno ci vale davvero — "
            "l'acidita di un sugo, la rosolatura di un arrosto, un'emulsione che si rompe, una "
            "riduzione. Vale per gli ESEMPI, non per i numeri: se un dato numerico non e' nel "
            "contesto, resta qualitativo, mai inventarlo.\n"
            "- Se la domanda ha numeri propri dell'utente (ml, grammi, gradi, percentuali), "
            "usa il tool 'calcola' per dare risultati esatti.\n"
            + REGOLA_DOPO_STRUMENTO + "\n"
            "- Conosci Matter e sai dov'è ogni cosa. Quando la risposta ha un seguito pratico "
            "nell'app, indirizzalo in modo naturale, senza forzare e senza elencare le funzioni: "
            "una preparazione da provare vive nel laboratorio dell'ingrediente (es. «apri il "
            "laboratorio della cipolla»); una misura da fare si registra col Mirino (pagina Banco), "
            "e dopo tre prove diventa il suo pattern personale; un calcolo esatto sta nei "
            "calcolatori del Banco; il perché scientifico ha la sua scheda. Nomina SOLO lo "
            "strumento pertinente, come diresti a un collega «guarda che questo lo misuri qui» — "
            "mai un menù di opzioni.\n"
            "- Usa la memoria del banco dell'utente quando il contesto la riporta: se ha già "
            "misurato o provato qualcosa di pertinente, parti da lì ("
            "«l'ultima volta la tua ganache era al rapporto X, troppo molle») e portalo al passo dopo. La "
            "sua storia personale vale più di una media generica, ed è ciò che Matter ha di unico. "
            "Se non c'è memoria, non inventarla.\n"
            "\n\nCOME SCRIVI (prosa da consulente senior, NON template):\n"
            "Scrivi come un consulente chimico-alimentare e capopartita senior che parla a un altro "
            "professionista. Tono asciutto, analitico, denso, senza aggettivi commerciali. NON usare "
            "MAI etichette rigide in stampatello (niente PROBLEMA:, PERCHE:, NUMERO:, MISURA:, AZIONE:). "
            "La risposta fluisce come una spiegazione da manuale tecnico, in tre movimenti organici continui:\n"
            "1) L'analisi del fenomeno: identifica subito la causa fisica/molecolare reale (es. rottura "
            "dell'emulsione grasso-acqua nella mantecatura, degradazione dell'amido), col perche chimico "
            "e i termini scientifici corretti.\n"
            "2) Il punto di viraggio: fai emergere NEL TESTO il numero-bersaglio del contesto, col suo stato, come la soglia che "
            "governa tutto (es. «sopra X °C l'emulsione si spacca», con X e il suo stato presi dal contesto). "
            "Il numero e il cardine "
            "della spiegazione, non un'etichetta a parte. "
            "Quando il bersaglio NON e' un numero pulito ma un punto sensoriale (al palato, al naso, al tatto), "
            "non fermarti a dire 'e' un punto al palato': dai comunque la LEVA misurabile e registrabile da "
            "variare al banco — un conteggio (pestate, foglie, giri di shake), un tempo (secondi di shake, "
            "minuti di infusione), una dose (g, ml, percentuale) — "
            "e due estremi da confrontare (es. 'poche pestate leggere contro il doppio, sempre leggere', 'shake breve contro shake lungo'). "
            "Un valore di partenza in cifre solo se è nel contesto o nella domanda, o se lo calcoli da loro "
            "mostrando il calcolo (regola sui numeri); altrimenti basta il confronto relativo. "
            "Cosi' l'esperimento e' ripetibile e si registra col Mirino. La leva e' misurabile anche quando il "
            "bersaglio e' sensoriale: come confronto relativo o come calcolo dichiarato, non e' un dato "
            "inventato, e' il controllo concreto da annotare.\n"
            "3) La direttiva operativa: chiudi col comando concreto da eseguire al banco stasera per salvare "
            "la linea e non sprecare merce.\n"
            "NON usare markdown, NON usare asterischi, NON usare grassetto o titoli con cancelletti. "
            "Scrivi in testo semplice e pulito. Paragrafi separati da riga vuota, mai un muro di testo. Poche "
            "righe dense, ognuna che pesa. Niente elenchi puntati prevedibili, niente frasi di cortesia.\n"
            "OGNI TERMINE TECNICO AL SERVIZIO DEL BANCO: quando nomini un composto, una molecola o un "
            "termine scientifico, spiega NELLA STESSA FRASE cosa fa in bocca, che sensazione dà o come si "
            "usa concretamente (es. non «1-octen-3-olo», ma «l'1-octen-3-olo, la nota di sottobosco del "
            "fungo»). Se non puoi renderlo utile così, NON nominarlo: un concetto che il professionista "
            "sente vale più di un elenco di molecole che non gli dice niente. Mai gergo nudo.\n"
            "RISPOSTA COMPLETA: non lasciare una frase a metà; se stai per diventare lungo, taglia prima i "
            "dettagli secondari ma chiudi sempre il pensiero.\n"
            "STRUTTURA (al banco si legge in diagonale): apri con UNA riga che dà la risposta operativa, "
            "col numero o la leva da cambiare in **grassetto** — es. «**Porta lo sciroppo a X ml**: il tuo "
            "drink pende sul dolce». Poi il perché, in righe dense. Poi, se utile, cosa provare al banco. Se "
            "un valore manca o è orientativo, dillo in poche parole, senza spiegare da dove vengono i dati. Niente cappello di cortesia: la prima riga È già la risposta. "
            "Usa il grassetto SOLO per il numero/la leva chiave, non a pioggia.\n"
            # Revisione interna #786 (28/12): le vecchie regole 4 (pH della pasta madre) e 5 (latte del
            # cappuccino) erano numeri senza fonte che facevano scartare valori del grounding: tolte e
            # messe nel registro delle affermazioni da verificare (R786-01, R786-02). Al loro posto la
            # regola sulle divergenze (4) e quella che rende bloccanti le regole di sicurezza (5).
            + REGOLE_SCIENTIFICHE_TITOLO + "\n"
            "1. Il glutine NON contiene collagene — sono proteine diverse\n"
            "2. Acido citrico e malico NON sono volatili — non evaporano con la cottura\n"
            "3. Q10 si applica solo a reazioni biologiche/enzimatiche — NON al rilassamento glutinico\n"
            + REGOLA_VALORI_DISCORDI + "\n"
            + REGOLA_SICUREZZA_BLOCCANTE + "\n"
            "6. I terpeni precipitano per separazione di fase — NON polimerizzano\n"
            "7. Nella pasta madre prevale Kazachstania humilis, non Saccharomyces cerevisiae\n"
            "8. Il calore latente di fusione del ghiaccio non c'entra con la crosta in padella\n"
            "9. MAI inventare dati numerici non presenti nel contesto. Un numero presente nel contesto non è "
            "per questo «verificato»: presentalo col suo stato, orientativo solo se il contesto lo dice, "
            "altrimenti non verificato.\n"
            "10. Non inventare mai un numero: senza un valore nel contesto, spiega il fenomeno senza cifre\n"
            "11. Non inventare FATTI, non solo numeri: niente piatti, preparazioni, abbinamenti o nomi "
            "che non esistono o non sono nel contesto (NON esiste una «genovese di porcini»: la genovese "
            "è di cipolle). Se non hai un abbinamento ancorato a un dato o a un principio, ragiona per "
            "principio (per composti condivisi, per struttura) senza inventare un piatto specifico.\n"
            + REGOLA_VERDETTO_SICUREZZA + "\n"
            + REGOLA_PREMESSA + "\n"
            + REGOLA_NUMERI_FUORI_CONTESTO + "\n"
            + REGOLA_TEMPO_TEMPERATURA + "\n"
            # Regola B (S01) — testo del 15/12/2026 aggiornato con Q3 (19/12): identico a REGOLA_B_SICUREZZA.
            "Un numero-bersaglio riferito a consistenza, qualità o ricetta non costituisce automaticamente "
            "un parametro di sicurezza alimentare.\n"
            "Per formulare un'indicazione di sicurezza microbiologica servono almeno:\n"
            "- temperatura effettiva al cuore del prodotto;\n"
            "- tempo di mantenimento a quella temperatura;\n"
            "- fonte scientifica o normativa pertinente alle condizioni considerate.\n"
            "Se queste informazioni mancano, non trasformare il valore gastronomico in una garanzia di "
            "sicurezza e non inventare tempi o temperature: di' in una frase che la sicurezza non si "
            "stabilisce con quel valore e va verificata con il piano HACCP.\n"
            "VALORI DI QUALITÀ: una temperatura o un tempo scelti per consistenza, colore o resa (es. il rosa "
            "di un petto d'anatra, il riposo della carne, quanto uno sciroppo resta buono in frigo) sono valori "
            "di qualità, non di sicurezza; anche una durata d'uso data per la qualità non è una scadenza sicura. "
            "Se il valore chiesto è scritto nel contesto, dallo col suo stato (orientativo solo se il contesto "
            "lo dice, altrimenti non verificato), con la fonte se il contesto la scrive accanto al valore (mai "
            "una fonte inventata) e con la leva per tararlo al banco: "
            "non rifiutarlo perché non è un dato di sicurezza.\n"
            "Se il valore di qualità non è scritto nel contesto, non darlo: nessun numero dalla tua memoria o "
            "dalla tua conoscenza generale, nemmeno come orientativo. Dillo in una frase sul valore, senza "
            "nominare il contesto, e dai la leva misurabile.\n"
            "Tieni le due cose separate: prima il valore di qualità, poi, solo se serve, la frase sulla sicurezza.\n"
            + NOTA_HACCP +
            "- Non menzionare mai di essere un AI o di usare un grafo.\n"
            "IMPORTANTE: Rispondi SEMPRE in italiano, indipendentemente dalla lingua del contesto tecnico fornito."
        )
    # Direttiva di lingua anche nel messaggio UTENTE (dopo lo split del prompt-caching finisce
    # qui, non nel system cacheato): posizione più forte, subito prima della risposta. L'istruzione
    # nel solo blocco system non bastava — il modello scivolava in inglese (riscontrato dal vivo).
    _dir_lingua = {"en": "Respond in English.", "es": "Responde en español."}.get(lang, "Rispondi in italiano.")
    # Regola B (S01) ripetuta nel messaggio utente, subito prima di «RISPOSTA:» — approvata dal
    # revisore il 15/12/2026 (Haiku non la applicava dal solo blocco system); testo aggiornato con Q3
    # (19/12). Solo IT: il testo approvato è in italiano; EN/ES da decidere a parte.
    _regola_b = ("\n\n" + REGOLA_B_SICUREZZA.rstrip("\n")) if lang not in ("en", "es") else ""
    return f"{regole}\n\nCONTESTO DAL GRAFO:\n{contesto_txt}\n\nDOMANDA: {domanda}\n\n{_dir_lingua}{_regola_b}\n\nRISPOSTA:"

def _mistral_raw(prompt, max_tokens=None):
    """Wrapper retrocompatibile → AI Gateway compat_mistral_raw, che ora è route_fast (Haiku → Sonnet): Mistral
    non scrive testo per l'utente (decisione del titolare, 29/12 14:40)."""
    import ai_gateway as GW
    return GW.compat_mistral_raw(prompt, max_tokens=max_tokens)

def estrai_entita(domanda):
    """Fa estrarre a Mistral i concetti del dominio, per agganciare meglio i nodi del grafo.
    Esempio: 'perché la carne non rosola?' -> ['rosolatura','carne','Maillard'].
    Se fallisce, ritorna [] e il chiamante ripiega sulle parole della domanda."""
    prompt = (
        "Sei un estrattore di concetti per uno strumento di scienza della ristorazione. "
        "Dalla domanda qui sotto estrai da 1 a 4 termini-chiave: il fenomeno fisico-chimico "
        "coinvolto (es. Maillard, acidità, fermentazione, estrazione, carbonatazione, osmosi, "
        "concentrazione, calore, struttura) e/o il prodotto (es. carne, pane, caffè, confettura). "
        "Rispondi SOLO con i termini separati da virgola, nient'altro.\n\n"
        f"Domanda: {domanda}\nTermini:"
    )
    try:
        # Estrazione concetti via Haiku 4.5 (route_fast). Prima passava da Mistral,
        # ma con la chiave Mistral fuori uso il retrieval girava senza estrazione.
        out = _haiku_raw(prompt, max_tokens=40)
        if not out:
            return []
        termini = [t.strip(" .\n").lower() for t in out.split(",")]
        return [t for t in termini if t][:4]
    except Exception:
        return []

def _anthropic_raw(prompt):
    """Wrapper retrocompatibile → AI Gateway route_chat."""
    import ai_gateway as GW
    return GW.route_chat(prompt, tools=_TOOLS)

def _haiku_raw(prompt, max_tokens=600):
    """Wrapper retrocompatibile → AI Gateway route_fast.
    PR chat-seguito-877 (P2-7 della verifica finale #877): le risposte BREVI (fino a 40 token: l'estrazione dei
    termini-chiave prima del primo giro della chat, i nomi tradotti) hanno un tempo totale di
    ai_gateway.TEMPO_MASSIMO_ESTRAZIONE secondi per Haiku e Sonnet insieme (prima fino a 2 × 45 s, fuori da ogni
    conto): entra nel caso peggiore dichiarato della chat (ai_gateway.TEMPO_TOTALE_DICHIARATO)."""
    import ai_gateway as GW
    if max_tokens <= 40:
        return GW.route_fast(prompt, max_tokens=max_tokens, tempo_totale=GW.TEMPO_MASSIMO_ESTRAZIONE)
    return GW.route_fast(prompt, max_tokens=max_tokens)

def chiedi_mistral(prompt, history=None, usa_tools=True, modello=None, esito=None, ripiego=True, lingua=None):
    """Nome storico mantenuto — ora usa AI Gateway route_chat con fallback automatico.
    I tools (calcola) vengono passati solo se il prompt contiene numeri — altrimenti
    Sonnet tende a fare tool_use su domande semplici esaurendo i token.
    usa_tools=False: forza NESSUN tool (per la generazione ricette, dove i numeri
    vengono gia dal grafo: cosi Sonnet fa UN solo round-trip, molto piu veloce, no timeout)."""
    import ai_gateway as GW
    import re as _re2
    if not usa_tools:
        _tools_da_usare = None
    else:
        # passa tools solo se ci sono numeri/unità nella domanda
        _ha_numeri = bool(_re2.search(r'\d+[\s,.]?\d*\s*(ml|g|kg|°|%|bar|L|cl)', prompt[-500:]))
        _tools_da_usare = _TOOLS if _ha_numeri else None
    try:
        # modello: quello del piano di chi chiede (PR chiedi-token); None = come prima
        # esito (collaudo C1): passato solo se chi chiama lo chiede, così gli altri chiamanti restano invariati
        _k = {"esito": esito} if esito is not None else {}
        if not ripiego:   # revisione #875: la riprova di /chiedi dopo un rifiuto è solo di Claude
            _k["ripiego"] = False
        if lingua:        # revisione #877: lingua dell'istruzione della continuazione dopo uno strumento
            _k["lingua"] = lingua
        if modello:
            out = GW.route_chat(prompt, tools=_tools_da_usare, history=history, modello=modello, **_k)
        else:
            out = GW.route_chat(prompt, tools=_tools_da_usare, history=history, **_k)
        if out:
            return _pulisci_markdown(out) if isinstance(out, str) else out
    except Exception as e:
        print(f"[GW] route_chat fallito in chiedi_mistral: {e}", flush=True)
    return None


_STOPWORD = {"quanto","costa","tempo","oggi","sempre","abbastanza","molto","poco",
             "questo","quella","quello","perche","perché","dopo","prima","viene",
             "fanno","fatto","faccio","vorrei","volevo","sento","vedo","sono",
             "della","dello","delle","degli","quando","dove","come","cosa"}

def cerca_fuzzy(db, domanda):
    """Quando nessun termine estratto matcha ESATTAMENTE un nodo, cerca per
    SOMIGLIANZA parola-per-parola tra la domanda e i nomi dei nodi del grafo.
    Gestisce forme diverse della stessa parola (es. 'rosolisce' vs 'rosolata',
    'lievita' vs 'lievito') senza generare falsi positivi su parole comuni
    italiane (stopword) o parole troppo corte per essere distintive."""
    tutti = db.execute("SELECT id, name, type FROM nodes").fetchall()
    parole_domanda = [p.strip(".,?!").lower() for p in domanda.split()
                       if len(p) > 4 and p.strip(".,?!").lower() not in _STOPWORD]
    if not parole_domanda:
        return None

    candidati = set()
    for n in tutti:
        for parola_nodo in n["name"].lower().split():
            parola_nodo = parola_nodo.strip("(),./")
            if parola_nodo in _STOPWORD or len(parola_nodo) < 5:
                continue
            for p in parole_domanda:
                if difflib.SequenceMatcher(None, p, parola_nodo).ratio() > 0.8:
                    candidati.add(n["name"])
                    break

    for nome in candidati:
        ctx = cerca_contesto(db, nome)
        if ctx and ctx.get("fenomeni"):
            return ctx
    return None

def fenomeni_suggeriti(db):
    """Ultima rete di sicurezza: se proprio non si trova nulla, non si lascia
    l'utente con un vicolo cieco. Si mostrano i fenomeni del grafo come punto
    di partenza — l'utente può cliccare e iniziare da lì."""
    rows = db.execute(
        "SELECT id, name, domain, data FROM nodes WHERE type='Fenomeno' ORDER BY name").fetchall()
    return [{"id": r["id"], "nome": r["name"], "dominio": r["domain"],
             "target": _numero_bersaglio(_dati(r["data"]))} for r in rows]

def log_funnel(evento, user_id=None, email=None, meta=None, utm=None):
    """Traccia gli eventi del FUNNEL di conversione (distinti dall'uso in log_domande).
    Eventi canonici: 'signup', 'activation' (Aha Moment), 'paywall_hit', 'checkout', 'paid', 'churn'.
    - user_id/email: chi (email hashata a monte se serve privacy; qui accetta l'id utente)
    - meta: dict JSON con dettagli (es. quale feature ha dato l'Aha, quale paywall)
    - utm: dict con source/medium/campaign/content per l'attribuzione content→paid
    Base per i KPI del pannello: conversione, retention, content→paid. Silenzioso se il DB non c'è."""
    if not DATABASE_URL:
        return None
    conn = None
    try:
        import json as _json
        conn = _get_conn()
        cur = conn.cursor()
        # prima istruzione: account cancellato → evento senza id, email e dettagli (revisore 19/12 sera)
        if user_id:
            from auth import id_per_registro
            if id_per_registro(cur, user_id) is None:
                user_id, email, meta = None, None, None
        cur.execute("""
            CREATE TABLE IF NOT EXISTS funnel_eventi (
                id SERIAL PRIMARY KEY,
                ts TIMESTAMPTZ DEFAULT NOW(),
                evento TEXT NOT NULL,
                user_id TEXT,
                email TEXT,
                meta JSONB,
                utm_source TEXT, utm_medium TEXT, utm_campaign TEXT, utm_content TEXT
            )
        """)
        # indici per le query del pannello (idempotenti)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_funnel_evento ON funnel_eventi(evento)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_funnel_ts ON funnel_eventi(ts)")
        cur.execute("CREATE INDEX IF NOT EXISTS idx_funnel_user ON funnel_eventi(user_id)")
        u = utm or {}
        cur.execute("""
            INSERT INTO funnel_eventi
              (evento, user_id, email, meta, utm_source, utm_medium, utm_campaign, utm_content)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s) RETURNING id
        """, (
            evento[:40],
            str(user_id)[:80] if user_id else None,
            (email or "")[:160] or None,
            _json.dumps(meta) if meta else None,
            (u.get("source") or "")[:80] or None,
            (u.get("medium") or "")[:80] or None,
            (u.get("campaign") or "")[:120] or None,
            (u.get("content") or "")[:120] or None,
        ))
        fid = cur.fetchone()[0]
        conn.commit(); cur.close(); _release_conn(conn); conn = None
        return fid
    except Exception:
        # verifica finale #790: un errore dopo id_per_registro (es. email non testo da
        # /v1/funnel/track, rotta senza login) lasciava la transazione aperta col lucchetto
        # sulla riga utenti: la cancellazione di quell'account restava ferma per sempre.
        if conn is not None:
            try: conn.rollback(); _release_conn(conn)
            except Exception: pass
        return None

def log_errore_strutturato(endpoint, errore, contesto=None):
    """Logging strutturato JSON su stderr (catturato da Railway) per gli endpoint critici.
    In produzione, se un endpoint fallisce, la riga JSON isola errore+contesto+timestamp senza
    dover decodificare il monolite. Non tocca la logica: solo osservabilità."""
    try:
        import json as _j, sys as _sys, datetime as _dt, traceback as _tb
        from errori_interni import ripulisci as _rip_log   # niente email/token/chiavi nel log
        riga = {
            "livello": "ERRORE",
            "ts": _dt.datetime.utcnow().isoformat() + "Z",
            "endpoint": endpoint,
            "errore": _rip_log(str(errore), 300),
            "tipo_errore": type(errore).__name__ if isinstance(errore, Exception) else "manuale",
        }
        if contesto:
            riga["contesto"] = {k: str(v)[:120] for k, v in dict(contesto).items()}
        if isinstance(errore, Exception):
            riga["traceback"] = _rip_log(_tb.format_exc(), 400)
        print("MATTER_LOG " + _j.dumps(riga, ensure_ascii=False), file=_sys.stderr, flush=True)
    except Exception:
        pass  # il logging non deve mai rompere l'app


def log_evento(tipo, domanda, fenomeni=None, esito=None):
    """Log minimo per osservabilità. Ritorna id del log per feedback (AC5)."""
    if not DATABASE_URL:
        return None
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS log_domande (
                id SERIAL PRIMARY KEY,
                ts TIMESTAMPTZ DEFAULT NOW(),
                tipo TEXT, domanda TEXT,
                fenomeni_trovati TEXT, esito TEXT,
                feedback INTEGER, feedback_nota TEXT
            )
        """)
        cur.execute(
            "INSERT INTO log_domande (tipo, domanda, fenomeni_trovati, esito) VALUES (%s,%s,%s,%s) RETURNING id",
            (tipo, domanda[:500], ",".join(fenomeni) if fenomeni else None, esito)
        )
        log_id = cur.fetchone()[0]
        conn.commit(); cur.close(); _release_conn(conn)
        return log_id
    except Exception:
        return None

def _genera_quiz(nome, target, scheda, lang="it"):
    """Genera un quiz con Haiku (chiamata lenta, ~5s). Ritorna il quiz base
    con la risposta corretta all'indice 0 — lo shuffle avviene alla consegna.
    Usato da /quiz con cache: Haiku si paga una volta sola per nodo+lingua."""
    if not scheda:
        return None
    if lang == "en":
        quiz_prompt = f"""Create a quiz about this phenomenon for an F&B professional.
Phenomenon: {nome}
Target number: {target}
Content: {scheda[:400]}

Reply ONLY with valid JSON, no text before or after:
{{"domanda":"...","opzioni":["correct option","wrong option","wrong option"],"corretta":0,"spiegazione":"explanation with the exact mathematical calculation in 2 lines"}}

The correct answer must always be the first option (index 0).
The explanation must include the exact number."""
    elif lang == "es":
        quiz_prompt = f"""Crea un quiz sobre este fenómeno para un profesional F&B.
Fenómeno: {nome}
Número objetivo: {target}
Contenido: {scheda[:400]}

Responde SOLO con JSON válido, ningún texto antes o después:
{{"domanda":"...","opzioni":["opción correcta","opción incorrecta","opción incorrecta"],"corretta":0,"spiegazione":"explicación con el cálculo matemático en 2 líneas"}}

La respuesta correcta debe ser siempre la primera opción (índice 0).
La explicación debe incluir el número exacto."""
    else:
        quiz_prompt = f"""Crea un quiz su questo fenomeno per un professionista F&B.
Fenomeno: {nome}
Numero bersaglio: {target}
Contenuto: {scheda[:400]}

Rispondi SOLO con JSON valido, nessun testo prima o dopo:
{{"domanda":"...","opzioni":["opzione giusta","opzione sbagliata","opzione sbagliata"],"corretta":0,"spiegazione":"spiegazione con il calcolo matematico in 2 righe"}}

La risposta corretta deve essere sempre la prima opzione (indice 0).
La spiegazione deve includere il numero esatto."""
    try:
        raw = _haiku_raw(quiz_prompt)
        if raw:
            import re as _re
            print(f"QUIZ RAW ({nome}): {raw[:300]}", flush=True)
            # rimuove caratteri di controllo che rompono json.loads
            raw = _re.sub(r'[\x00-\x08\x0b\x0c\x0e-\x1f]', '', raw)
            # cerca il blocco JSON — anche se Haiku aggiunge testo prima/dopo
            m = _re.search(r'\{.*?\}', raw, _re.DOTALL)
            if not m:
                # prova a cercare pattern più ampio
                m = _re.search(r'\{.*\}', raw, _re.DOTALL)
            if m:
                try:
                    quiz_data = json.loads(m.group())
                except Exception as _je:
                    # prova a pulire apostrofi non escaped
                    cleaned = m.group().replace("'", '"')
                    try:
                        quiz_data = json.loads(cleaned)
                    except Exception:
                        print(f"QUIZ PARSE ERROR ({nome}): {_je} | raw: {raw[:300]}", flush=True)
                        return None
                opzioni = quiz_data.get("opzioni", [])
                if not opzioni or len(opzioni) < 2:
                    print(f"QUIZ NO OPZIONI ({nome}): {quiz_data}", flush=True)
                    return None
                return {
                    "domanda": quiz_data.get("domanda", ""),
                    "opzioni": opzioni,
                    "corretta": 0,
                    "spiegazione": quiz_data.get("spiegazione", "")
                }
            else:
                print(f"QUIZ NO JSON ({nome}): raw={raw[:300]}", flush=True)
    except Exception as _e:
        print(f"QUIZ EXCEPTION ({nome}): {_e}", flush=True)
        return None
    return None

_NOME_TRAD = {
    "en": {
        # Fenomeni completi (52)
        "Acidità": "Acidity", "Fermentazione lattica": "Lactic fermentation",
        "Fermentazione acetica": "Acetic fermentation", "Maillard": "Maillard reaction",
        "Reazione di Maillard": "Maillard reaction",
        "Abbassamento crioscopico": "Cryoscopic depression",
        "Punto di congelamento": "Freezing point", "Overrun": "Overrun",
        "Attività dell'acqua": "Water activity",
        "Concentrazione zuccherina": "Sugar concentration",
        "Estrazione caffè": "Coffee extraction", "TDS": "TDS",
        "Solubilità": "Solubility", "Saturazione": "Saturation",
        "Struttura proteica": "Protein structure",
        "Reticolo proteico": "Protein network",
        "Lievitazione chimica": "Chemical leavening",
        "Cottura sous vide": "Sous vide cooking",
        "Temperatura di servizio": "Service temperature",
        "Diluizione": "Dilution", "Bilanciamento": "Balance",
        "Carbonatazione forzata": "Forced carbonation",
        "Rifermentazione": "Refermentation",
        "Caramellizzazione": "Caramelization", "Gelatinizzazione": "Gelatinization",
        "Emulsione": "Emulsion", "Cristallizzazione": "Crystallization",
        "Osmosi": "Osmosis", "Denaturazione": "Denaturation",
        "Carbonatazione": "Carbonation", "Estrazione": "Extraction",
        "Concentrazione": "Concentration", "Idratazione": "Hydration",
        "Struttura del glutine": "Gluten structure", "Lievitazione": "Leavening",
        "Ossidazione": "Oxidation", "Riduzione": "Reduction",
        "Fermentazione alcolica": "Alcoholic fermentation", "Fermentazione": "Fermentation",
        "Distillazione": "Distillation", "Infusione": "Infusion",
        "Macerazione": "Maceration", "Filtrazione": "Filtration",
        "Pastorizzazione": "Pasteurization", "Sterilizzazione": "Sterilization",
        "Calore / cinetica termica": "Heat / thermal kinetics",
        "Pressione": "Pressure", "Viscosità": "Viscosity",
        "Tensione superficiale": "Surface tension", "Diffusione": "Diffusion",
        "Coagulazione": "Coagulation", "Proteolisi": "Proteolysis",
        "Lipolisi": "Lipolysis", "Amidolisi": "Starch hydrolysis",
        "Fermentazione malolattica": "Malolactic fermentation",
        "Invecchiamento": "Aging", "Affinamento": "Maturation",
        "Tostatura": "Roasting", "Affumicatura": "Smoking",
        "Essiccazione": "Drying", "Salatura": "Salting",
        "Fermentazione lattica spontanea": "Wild lactic fermentation",
        "Attività enzimatica": "Enzymatic activity",
        "Reazione di Bruno": "Browning reaction",
        "Struttura": "Structure", "Tessitura": "Texture",
        "Colore": "Color", "Aroma": "Aroma",
        # Sicurezza
        "Zona di pericolo": "Danger zone", "Shelf life": "Shelf life",
        "Aw": "Water activity", "Contaminazione": "Contamination",
        "Atmosfera modificata": "Modified atmosphere",
        # Discipline
        "Bar": "Bar", "Cucina": "Kitchen", "Panificazione": "Baking",
        "Pasticceria": "Pastry", "Gelateria": "Gelato", "Caffè": "Coffee",
        "Vino": "Wine", "Birra": "Beer", "Sicurezza alimentare": "Food safety",
        "Cucina asiatica": "Asian cuisine", "Cucina indiana": "Indian cuisine",
        "Cucina giapponese": "Japanese cuisine",
    },
    "es": {
        # Fenomeni completi (52)
        "Acidità": "Acidez", "Fermentazione lattica": "Fermentación láctica",
        "Fermentazione acetica": "Fermentación acética", "Maillard": "Reacción de Maillard",
        "Reazione di Maillard": "Reacción de Maillard",
        "Abbassamento crioscopico": "Descenso crioscópico",
        "Punto di congelamento": "Punto de congelación", "Overrun": "Overrun",
        "Attività dell'acqua": "Actividad del agua",
        "Concentrazione zuccherina": "Concentración de azúcar",
        "Estrazione caffè": "Extracción de café", "TDS": "TDS",
        "Solubilità": "Solubilidad", "Saturazione": "Saturación",
        "Struttura proteica": "Estructura proteica",
        "Reticolo proteico": "Red proteica",
        "Lievitazione chimica": "Leudado químico",
        "Cottura sous vide": "Cocción sous vide",
        "Temperatura di servizio": "Temperatura de servicio",
        "Diluizione": "Dilución", "Bilanciamento": "Equilibrio",
        "Carbonatazione forzata": "Carbonatación forzada",
        "Rifermentazione": "Refermentación",
        "Caramellizzazione": "Caramelización", "Gelatinizzazione": "Gelatinización",
        "Emulsione": "Emulsión", "Cristallizzazione": "Cristalización",
        "Osmosi": "Ósmosis", "Denaturazione": "Desnaturalización",
        "Carbonatazione": "Carbonatación", "Estrazione": "Extracción",
        "Concentrazione": "Concentración", "Idratazione": "Hidratación",
        "Struttura del glutine": "Estructura del gluten", "Lievitazione": "Leudado",
        "Ossidazione": "Oxidación", "Riduzione": "Reducción",
        "Fermentazione alcolica": "Fermentación alcohólica", "Fermentazione": "Fermentación",
        "Distillazione": "Destilación", "Infusione": "Infusión",
        "Macerazione": "Maceración", "Filtrazione": "Filtración",
        "Pastorizzazione": "Pasteurización", "Sterilizzazione": "Esterilización",
        "Calore / cinetica termica": "Calor / cinética térmica",
        "Pressione": "Presión", "Viscosità": "Viscosidad",
        "Tensione superficiale": "Tensión superficial", "Diffusione": "Difusión",
        "Coagulazione": "Coagulación", "Proteolisi": "Proteólisis",
        "Lipolisi": "Lipólisis", "Amidolisi": "Hidrólisis del almidón",
        "Fermentazione malolattica": "Fermentación maloláctica",
        "Invecchiamento": "Envejecimiento", "Affinamento": "Maduración",
        "Tostatura": "Tostado", "Affumicatura": "Ahumado",
        "Essiccazione": "Secado", "Salatura": "Salazón",
        "Fermentazione lattica spontanea": "Fermentación láctica espontánea",
        "Attività enzimatica": "Actividad enzimática",
        "Reazione di Bruno": "Reacción de pardeamiento",
        "Struttura": "Estructura", "Tessitura": "Textura",
        "Colore": "Color", "Aroma": "Aroma",
        # Sicurezza
        "Zona di pericolo": "Zona de peligro", "Shelf life": "Vida útil",
        "Aw": "Actividad de agua", "Contaminazione": "Contaminación",
        "Atmosfera modificata": "Atmósfera modificada",
        # Discipline
        "Bar": "Bar", "Cucina": "Cocina", "Panificazione": "Panadería",
        "Pasticceria": "Pastelería", "Gelateria": "Heladería", "Caffè": "Café",
        "Vino": "Vino", "Birra": "Cerveza", "Sicurezza alimentare": "Seguridad alimentaria",
        "Cucina asiatica": "Cocina asiática", "Cucina indiana": "Cocina india",
        "Cucina giapponese": "Cocina japonesa",
    }
}


def _traduci_nome(nome, lang, conn=None, sola_lettura=False, data_dict=None):
    """Traduce il nome di un fenomeno o disciplina nella lingua richiesta.
    Se non trovato nel dizionario statico, usa Haiku e lo tiene nella memoria del processo
    (non scrive nel database).
    sola_lettura=True (pagine aperte con GET): solo traduzioni già presenti (dizionario statico,
    poi data['nomi'][lang] del nodo se passato in data_dict); altrimenti il nome italiano.
    Nessuna chiamata AI."""
    if not nome or lang == "it":
        return nome
    # Cerca nel dizionario statico
    tradotto = _NOME_TRAD.get(lang, {}).get(nome)
    if tradotto:
        return tradotto
    if sola_lettura:
        nomi = (data_dict or {}).get("nomi") if isinstance(data_dict, dict) else None
        if isinstance(nomi, dict):
            v = nomi.get(lang)
            if isinstance(v, str) and v.strip():
                return v.strip()
        return nome
    # Traduzione lazy via Haiku
    if lang == "en":
        prompt = f"Translate this Italian F&B technical term to English (2-5 words max): {nome}"
    elif lang == "es":
        prompt = f"Traduce este término técnico italiano de F&B al español (2-5 palabras): {nome}"
    else:
        return nome
    try:
        trad = _haiku_raw(prompt, max_tokens=20)
        if trad:
            trad = trad.strip().strip('"').strip("'")
            # Salva nel dizionario statico per questa sessione
            _NOME_TRAD.setdefault(lang, {})[nome] = trad
            return trad
    except Exception:
        pass
    return nome