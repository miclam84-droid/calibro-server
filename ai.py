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
_TOOLS = [
    {
        "name": "calcola",
        "description": "Esegui un calcolo deterministico esatto. Usa questo tool quando la domanda contiene numeri propri dell'utente (ml, gradi, grammi, Brix, temperatura...). Restituisce numero + interpretazione + leva d'azione.",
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
                        "brix_to_abv={brix}. Usa ESATTAMENTE questi nomi di parametri.")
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
            for k in ("ph_min","ph_max","ph_note","aw_min","aw_max",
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
                      "cristallizzazione_t","proteine_pct","note","fonte","segreto"):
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
# sistema IT del banco (vedi costruisci_prompt). Le righe di sicurezza sono quelle del 15/12, parola
# per parola. Non riformulare senza nuova approvazione.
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
    "Se il valore chiesto è scritto nel contesto, dallo come valore orientativo, con la fonte se il "
    "contesto la scrive accanto al valore (mai una fonte inventata) e con la leva per tararlo al banco: "
    "non rifiutarlo perché non è un dato di sicurezza.\n"
    "Se il valore di qualità non è scritto nel contesto, non darlo: nessun numero dalla tua memoria o "
    "dalla tua conoscenza generale, nemmeno come orientativo. Dillo in una frase sul valore, senza "
    "nominare il contesto, e dai la leva misurabile.\n"
    "Tieni le due cose separate: prima il valore di qualità, poi, solo se serve, la frase sulla sicurezza.\n"
)


# C2 (stato dei numeri, revisore 19/12 e direzione C1 del 23/12): ogni numero che arriva al modello
# porta il suo stato. Il contesto del grafo non dice per riga se un numero è verificato su fonte e
# condizioni: quindi è «orientativo», e la fonte vale solo dove è scritta accanto al numero.
# Nessun blocco del contesto si presenta come «verificato», «certificato» o da usare «esattamente».
STATO_NUMERI_FENOMENO = "Stato dei numeri: orientativi, fonte non indicata (non verificati)."
STATO_NUMERI_PRODOTTI = "Si manifesta in questi prodotti (numeri-bersaglio orientativi, fonte non indicata):"
STATO_NUMERI_ERRORI = "Errori possibili e loro causa (orientativi, fonte non indicata):"
STATO_NUMERI_FISICI = ("\n### Parametri fisici ingredienti (dal dataset Matter; valori orientativi: la fonte "
                       "vale solo dove è indicata, senza fonte non verificati):")
FONTE_NON_INDICATA = " · fonte non indicata (non verificato)"
# La fonte di un prodotto nel grafo è un campo unico per tutta la riga (es. «USDA FSIS» accanto a pH,
# Aw e temperatura): non dice quale valore copre. Si scrive così, mai come fonte di ogni valore.
FONTE_DELLA_RIGA = " · fonte indicata per il prodotto, non valore per valore: "

# Stato «verificato» (V): NON esiste nei dati di oggi. Per dire che un numero è verificato servirebbe,
# accanto al singolo valore, un campo con fonte puntuale + condizioni + significato del valore; nessun
# nodo, arco, ricetta o nota del grounding lo ha (le fonti sono per riga o assenti). Quindi nessun
# blocco del prompt usa «verificato»: tutti i numeri escono come orientativi, con fonte della riga,
# o non verificati. È voluto. Introdurre V richiede prima quel campo nei dati (decisione separata).

# Valori di sicurezza alimentare (HACCP-1, HACCP-3, regola B): mai sotto «valori orientativi» né
# coperti dalla fonte della riga. Blocco proprio, regola bloccante, fonte per singolo valore.
# Chiave del valore → (etichetta, chiave della sua fonte puntuale). Oggi nessun dato ha la fonte
# puntuale: ogni valore esce come «limite di sicurezza: fonte da verificare, segui il tuo piano HACCP».
# «t_conservazione» NON è qui: può essere di qualità (vino in cantina) o di sicurezza (catena del
# freddo) e il dato non lo dice; resta fra i parametri orientativi (caso non coperto, segnalato).
VALORI_SICUREZZA = {"t_sicurezza": ("T sicurezza", "t_sicurezza_fonte")}
TITOLO_SICUREZZA = (
    "\n### Valori di sicurezza alimentare (BLOCCANTI: non sono valori orientativi né di qualità e non si "
    "tarano al banco; la fonte del prodotto non vale per questi valori; senza tempo di mantenimento, "
    "condizioni e fonte puntuale non dicono che un alimento è sicuro: dillo e rimanda al piano HACCP "
    "del locale):"
)
SICUREZZA_SENZA_FONTE = "limite di sicurezza: fonte da verificare, segui il tuo piano HACCP"
SICUREZZA_FONTE_PUNTUALE = "fonte puntuale: "

# Regole IT al posto delle vecchie «REGOLE SCIENTIFICHE INVIOLABILI» (revisione interna #786, 28/12).
# Niente «inviolabili»: sono correzioni di errori ricorrenti, non valori certi. Le regole di sicurezza
# restano BLOCCANTI, senza numeri: un limite si dà solo con la fonte puntuale accanto.
REGOLE_SCIENTIFICHE_TITOLO = "REGOLE SCIENTIFICHE (correzioni di errori ricorrenti da non ripetere):"
REGOLA_VALORI_DISCORDI = (
    "4. Se un valore scritto in queste istruzioni e un valore del contesto o dei valori di riferimento "
    "non concordano per lo stesso caso, di' che i valori non concordano e riportali tutti e due: non "
    "scartarne uno e non sceglierne uno in silenzio."
)
REGOLA_SICUREZZA_BLOCCANTE = (
    "5. Le regole di sicurezza alimentare qui sotto (sicurezza microbiologica, valori di sicurezza del "
    "contesto, nota HACCP) sono BLOCCANTI: valgono sopra ogni valore di qualità, di ricetta o "
    "orientativo e non si allentano per dare una risposta più comoda. Non danno numeri: un limite di "
    "sicurezza si dà solo con la sua fonte puntuale scritta accanto, altrimenti si rimanda al piano "
    "HACCP del locale."
)


def costruisci_prompt(domanda, contesto, lang="it"):
    righe = []
    for f in contesto["fenomeni"]:
        righe.append("")
        righe.append(f"### Fenomeno: {f['name']} ({f['domain']})")
        righe.append(STATO_NUMERI_FENOMENO)
        sch = _scheda_lang(f["data"], lang)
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
            righe.append(STATO_NUMERI_PRODOTTI)
            for c in manif:
                tgt = c["data"].get("target",""); ruolo = c["data"].get("ruolo","")
                righe.append(f"  - {c['verso']} [{c['dominio']}]: {tgt} — {ruolo}")
        if tecn:
            righe.append("Si controlla con: " + ", ".join(c["verso"] for c in tecn))
    if contesto.get("errori"):
        righe.append("")
        righe.append(STATO_NUMERI_ERRORI)
        for e in contesto["errori"]:
            righe.append(f"  - {e}")
    contesto_txt = "\n".join(righe)

    # Aggiungi parametri fisici ingredienti se presenti
    fisici = contesto.get("prodotti_fisici", [])
    if fisici:
        righe_f = [STATO_NUMERI_FISICI]
        righe_s = []
        for p in fisici:
            nome = p.get("nome", "?")
            # valori di sicurezza: blocco a parte (TITOLO_SICUREZZA), mai fra gli orientativi
            for chiave, (etichetta, chiave_fonte) in VALORI_SICUREZZA.items():
                if chiave in p:
                    fonte_v = p.get(chiave_fonte)
                    righe_s.append(f"  {nome}: {etichetta} {p[chiave]} · "
                                   + (SICUREZZA_FONTE_PUNTUALE + str(fonte_v) if fonte_v else SICUREZZA_SENZA_FONTE))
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
                r += FONTE_NON_INDICATA
            righe_f.append(r)
        if len(righe_f) > 1:
            contesto_txt += "\n".join(righe_f)
        if righe_s:
            contesto_txt += "\n".join([TITOLO_SICUREZZA] + righe_s)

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
            "- Tone: colleague to colleague. The professional knows their craft — "
            "show them the physical why. No lectures, no obvious explanations.\n"
            "- Show cross-disciplinary connections naturally when they add value.\n"
            "- If the question contains specific numbers (ml, grams, degrees, percentages), "
            "use the 'calcola' tool for exact results.\n"
            "- HOW YOU WRITE (senior-consultant prose, NOT a template): write as a senior "
            "food-chemistry consultant and head chef talking to another professional. Dry, "
            "analytical, dense, no marketing adjectives. NEVER use rigid uppercase labels "
            "(no PROBLEM:, WHY:, NUMBER:, MEASURE:, ACTION:). The answer flows like a technical "
            "manual, in three organic continuous movements:\n"
            "1) The analysis of the phenomenon: name the real physical/molecular cause right away, "
            "with the chemical why and the correct scientific terms.\n"
            "2) The tipping point: let the target number from the context, with its status, surface IN THE TEXT as the threshold "
            "that governs everything (e.g. above 60°C the butter melts and the emulsion holds). The "
            "number is the hinge of the explanation, not a separate label. When the target is not a "
            "clean number but a sensory point, still give the measurable, recordable lever to vary at "
            "the bench — a count, a time, a dose — with a concrete starting value and two extremes to compare.\n"
            "3) The operational directive: close with the concrete action to run at the bench tonight.\n"
            "No markdown, no asterisks, no bold, no hash headings. Plain clean text, paragraphs "
            "separated by a blank line, never a wall of text.\n"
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
            "- Tono de colega a colega: muestra el porqué físico. Sin lecciones.\n"
            "- Si hay números del usuario (ml, gramos, grados), usa la herramienta calcola.\n"
            "- CÓMO ESCRIBES (prosa de consultor senior, NO una plantilla): escribe como un consultor "
            "químico-alimentario y jefe de partida senior que habla con otro profesional. Tono seco, "
            "analítico, denso, sin adjetivos comerciales. NUNCA uses etiquetas rígidas en mayúsculas "
            "(nada de PROBLEMA:, POR QUÉ:, NÚMERO:, MIDE:, ACCIÓN:). La respuesta fluye como un manual "
            "técnico, en tres movimientos orgánicos continuos:\n"
            "1) El análisis del fenómeno: identifica enseguida la causa física/molecular real, con el "
            "porqué químico y los términos científicos correctos.\n"
            "2) El punto de viraje: haz emerger EN EL TEXTO el número objetivo del contexto, con su estado, como el umbral que "
            "lo gobierna todo (p. ej. por encima de 60°C la mantequilla se funde y la emulsión aguanta). "
            "El número es el eje de la explicación, no una etiqueta aparte. Cuando el objetivo no es un "
            "número limpio sino un punto sensorial, da igualmente la palanca medible y registrable para "
            "variar en el trabajo — un recuento, un tiempo, una dosis — con un valor de partida concreto "
            "y dos extremos para comparar.\n"
            "3) La directiva operativa: cierra con la acción concreta para ejecutar esta noche.\n"
            "Sin markdown, sin asteriscos, sin negrita, sin títulos con almohadilla. Texto plano y "
            "limpio, párrafos separados por una línea en blanco, nunca un muro de texto.\n"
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
            "«l'ultima volta la tua ganache era 1:1, troppo molle») e portalo al passo dopo. La "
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
            "governa tutto (es. sopra i 60 gradi il burro fonde e l'emulsione tiene). Il numero e il cardine "
            "della spiegazione, non un'etichetta a parte. "
            "Quando il bersaglio NON e' un numero pulito ma un punto sensoriale (al palato, al naso, al tatto), "
            "non fermarti a dire 'e' un punto al palato': dai comunque la LEVA misurabile e registrabile da "
            "variare al banco — un conteggio (pestate, foglie, giri di shake), un tempo (secondi di shake, "
            "minuti di infusione), una dose (g, ml, percentuale) — con un valore di partenza concreto da tenere "
            "e due estremi da confrontare (es. '6 pestate leggere contro 12 decise', 'shake 8s contro 15s'). "
            "Cosi' l'esperimento e' ripetibile e si registra col Mirino. La leva e' misurabile anche quando il "
            "bersaglio e' sensoriale: non e' inventare un dato, e' dare il controllo concreto da annotare.\n"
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
            "col numero o la leva da cambiare in **grassetto** — es. «**Porta lo sciroppo a 15 ml**: il tuo "
            "3:2:1 pende sul dolce». Poi il perché, in righe dense. Poi, se utile, cosa provare al banco. Se "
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
            "8. Il calore latente di fusione del ghiaccio (334 J/g) non c'entra con la crosta in padella\n"
            "9. MAI inventare dati numerici non presenti nel contesto. Un numero presente nel contesto non è "
            "per questo «verificato»: presentalo come valore di riferimento o orientativo.\n"
            "10. Non inventare mai un numero: senza un valore nel contesto, spiega il fenomeno senza cifre\n"
            "11. Non inventare FATTI, non solo numeri: niente piatti, preparazioni, abbinamenti o nomi "
            "che non esistono o non sono nel contesto (NON esiste una «genovese di porcini»: la genovese "
            "è di cipolle). Se non hai un abbinamento ancorato a un dato o a un principio, ragiona per "
            "principio (per composti condivisi, per struttura) senza inventare un piatto specifico.\n"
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
            "Se il valore chiesto è scritto nel contesto, dallo come valore orientativo, con la fonte se il "
            "contesto la scrive accanto al valore (mai una fonte inventata) e con la leva per tararlo al banco: "
            "non rifiutarlo perché non è un dato di sicurezza.\n"
            "Se il valore di qualità non è scritto nel contesto, non darlo: nessun numero dalla tua memoria o "
            "dalla tua conoscenza generale, nemmeno come orientativo. Dillo in una frase sul valore, senza "
            "nominare il contesto, e dai la leva misurabile.\n"
            "Tieni le due cose separate: prima il valore di qualità, poi, solo se serve, la frase sulla sicurezza.\n"
            "SICUREZZA ALIMENTARE (HACCP): aggiungi la nota SOLO quando c'e' un rischio alimentare REALE, "
            "cioe' quando la domanda riguarda: pesce/carne/uova serviti CRUDI o poco cotti (tartare, "
            "carpaccio, marinati non cotti, uovo crudo, maionese con uovo crudo), conserve/sottoli, "
            "sottovuoto o cottura a bassa temperatura prolungata, stoccaggio/conservazione nel tempo, "
            "o un rischio microbiologico esplicito (listeria, salmonella, botulino, clostridi). "
            "Un piatto cotto normalmente NON fa scattare la nota, ANCHE SE contiene pesce, carne o uova "
            "(una ricetta con orata in padella NON e' sicurezza alimentare). Nominare un ingrediente "
            "fermentato (es. soia, miso) NON e' una domanda di sicurezza. Quando e SOLO quando scatta, "
            "AGGIUNGI in fondo alla risposta, su una riga nuova, esattamente questa nota:\n"
            "HACCP: questo è un principio generale — verifica sempre col tuo piano HACCP e con un consulente qualificato.\n"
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
    """Wrapper retrocompatibile → AI Gateway compat_mistral_raw."""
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
    """Wrapper retrocompatibile → AI Gateway route_fast."""
    import ai_gateway as GW
    return GW.route_fast(prompt, max_tokens=max_tokens)

def chiedi_mistral(prompt, history=None, usa_tools=True, modello=None):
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
        if modello:
            out = GW.route_chat(prompt, tools=_tools_da_usare, history=history, modello=modello)
        else:
            out = GW.route_chat(prompt, tools=_tools_da_usare, history=history)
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