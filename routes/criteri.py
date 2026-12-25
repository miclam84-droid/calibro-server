# -*- coding: utf-8 -*-
# MOTORE CRITERI (Laboratorio) — modulo pulito, NON tocca api_abbina.
# Decisioni congelate 8 ott 2026 (DECISIONI-LABORATORIO-CONGELATE).
#
# Regola costituzionale:
#   Matter NON assegna un voto alla compatibilita'. Mostra PERCHE' una relazione esiste.
#   Sempre: numero reale -> criterio -> interpretazione. Mai: numero inventato -> percentuale -> verdetto.
#
# Criteri V1: 1 BASE AROMATICA (composti condivisi reali) + 4 TRADIZIONE (archi documentati).
#
# Fix sistematici dopo test su dati reali (8 ott, giro largo):
#  - RISOLUZIONE NODO: preferiva la variante piu' ricca di dati (manzo->"manzo arrosto", caffe->"caffe filtro"
#    con 0 composti, cipolla->"cipolla arrostita"). Ora preferisce l'ingrediente CANONICO ahn_, scarta le
#    varianti arrosto/affumicato/filtro, e richiede che abbia davvero dei composti.
#  - FLOOD VARIANTI-PRODOTTO: brisket, fiorentina, ossobuco, tomahawk inondavano ogni ingrediente perche'
#    sono nodi 'Prodotto' che copiano la chimica del padre. Ora si abbina solo con INGREDIENTI canonici.
#  - ROBUSTEZZA: la soglia assoluta dava "Alta" a tutto (basilico 10 = manzo 179). Ora e' RELATIVA al
#    miglior risultato di quell'ingrediente.
#  - COUNT(DISTINCT) + filtro firma + padre<>base: restano (archi doppi, varianti dello stesso ingrediente).

from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import os
import json
from flask import Blueprint, jsonify, request
from db import connessione

bp = Blueprint("criteri", __name__)

DATABASE_URL = os.environ.get("DATABASE_URL")

_log = __import__("logging").getLogger("criteri")


def _errore(e):
    """Gestione errori: il dettaglio (ripulito) va nel log del server e su Sentry con un codice di
    riferimento (errori_interni); al client, admin compreso, solo il messaggio generico nella sua
    lingua con lo stesso codice (PR errori-generici: prima l'admin riceveva messaggio e traceback)."""
    return jsonify({"errore": _testo_errore(e)}), 500

# IT -> nome Ahn canonico, per i casi che la risoluzione per nome sbagliava.
_ALIAS = {
    "caffe": "coffee", "caffè": "coffee", "cioccolato": "cocoa", "cacao": "cocoa",
    "manzo": "beef", "cipolla": "onion", "melanzana": "eggplant", "melanzane": "eggplant",
    "pomodoro": "tomato", "aglio": "garlic", "limone": "lemon", "lime": "lime",
    "fragola": "strawberry", "basilico": "basil", "gambero": "shrimp", "gamberi": "shrimp",
    "maiale": "pork", "pollo": "chicken", "mela": "apple", "pera": "pear",
    "vino": "wine", "vino bianco": "white_wine", "vino rosso": "red_wine", "birra": "beer",
    "arancia": "orange", "banana": "banana", "ananas": "pineapple", "mango": "mango",
    "zenzero": "ginger", "menta": "mint", "rosmarino": "rosemary", "timo": "thyme",
    "prezzemolo": "parsley", "salvia": "sage", "cannella": "cinnamon", "vaniglia": "vanilla",
    "burro": "butter", "panna": "cream", "latte": "milk", "uovo": "egg", "uova": "egg",
    "salmone": "salmon", "tonno": "tuna", "patata": "potato", "carota": "carrot",
    "funghi": "mushroom", "zucca": "pumpkin", "miele": "honey", "mandorla": "almond",
    "nocciola": "hazelnut", "cocco": "coconut", "peperoncino": "chili",
}


def _parola_intera(parola, testo):
    """True se `parola` compare come parola intera in `testo` (no sottostringa).
    Evita match falsi tipo 'mela' dentro 'melanzana'. Gestisce frasi e accenti."""
    import re as _re
    return _re.search(r"(?<!\w)" + _re.escape(parola) + r"(?!\w)", testo) is not None


# Falsi botanici confermati: il nome contiene una parola-alias ma e' un'ALTRA specie.
# "mela cotogna" = cotogno, "mela malese"/"mela d'acqua"/"mela rosa" = Syzygium (pomo rosa),
# NON Malus. L'eredita'-gusto NON deve agganciarli al generico dell'alias.
# NB: "Mela Rosa dei Sibillini" e' invece una vera cultivar di melo -> NON in stop.
_EREDITA_STOP = {
    "mela cotogna", "mela malese", "mela d'acqua", "mela rosa",
}

# varianti "preparate" da evitare quando l'utente cerca l'ingrediente base
_PREP_RX = r"roast|smoke|dried|dry|filter|grill|fried|cured|_oil"


def _nome_composto(cid):
    """comp_pub_1_octanol -> '1 octanol'. Toglie prefissi tecnici, non inventa traduzioni."""
    s = (cid or "").replace("comp_", "")
    if s.startswith("pub_"):
        s = s[4:]
    elif s.startswith("matter_"):   # tag di provenienza curata: non e' parte del nome
        s = s[7:]
    return s.replace("_", " ").strip()


# Acidi NON volatili: compaiono tra i composti condivisi ma non sono aroma (non odorano).
# Vanno tolti dai "composti aromatici" mostrati. NB: gli acidi volatili e aroma-attivi
# (acetico, butirrico, propionico, isovalerico...) NON sono qui e restano.
_ACIDI_NON_VOLATILI = {
    "acido ascorbico", "acido citrico", "acido malico", "acido tartarico",
    "acido lattico", "acido fosforico", "acido chinico", "acido succinico",
    "acido ossalico", "acido gluconico", "acido fitico",
}


# Le connessioni passano dalla porta unica del pool: db.connessione() (vedi PULIZIA-BACKEND-DIARIO).


def _risolvi_nodo(cur, ingrediente):
    """Trova il nodo CANONICO con la chimica. Preferisce: ingrediente base (non arrosto/filtro),
    nodo ahn_, match esatto di nome, e con composti veri (nc>0). Ritorna (id, nome_mostrato) o None."""
    ing = (ingrediente or "").strip().lower()

    # 0) override Matter: ingredienti il cui nodo Ahn e' sbagliato/vuoto, corretti dal dataset
    #    proprietario (ginepro -> ing-ginepro, lime -> ing-lime). Vale SOLO se il nodo esiste
    #    gia' con composti (cioe' dopo l'import); altrimenti si prosegue con la risoluzione normale.
    _OVERRIDE = {"ginepro": "ing-ginepro", "lime": "ing-lime",
                 "uva moscato": "ing-uva-moscato", "uva moscata": "ing-uva-moscato",
                 "te verde": "ing-te-verde", "tè verde": "ing-te-verde",
                 "malto": "ing-malto", "pandan": "ing-pandan",
                 "issopo": "ing-issopo", "mirtillo rosso": "ing-mirtillo-rosso",
                 "mirtillo rosso europeo": "ing-mirtillo-rosso-europeo",
                 "grani del paradiso": "ing-grani-del-paradiso", "sudachi": "ing-sudachi",
                 "champignon": "ahn_mushroom",  # Agaricus = il fungo generico: nodo Ahn ricco (105 comp) invece dei 3 proprietari
                 "chiodi di garofano": "ahn_clove",  # = clove: nodo Ahn ricco (40 comp) invece dei 4 proprietari
                 "friarielli": "ing-it-friarielli",  # friarielli = cime di rapa (nome napoletano); canonico 'friarielli' dopo fusione batch 3
                 "olio di oliva": "ing-olio-evo-coratina",  # il nodo ricco (15 comp); evita l'ombra di fis_olive_oil_refined (vuoto)
                 "olio extravergine": "ing-olio-evo-coratina", "olio evo": "ing-olio-evo-coratina",
                 "fava": "ing-fava",
                 "finger lime": "ing-finger-lime", "cime di rapa": "ing-it-friarielli",
                 "semi di zucca": "ing-semi-di-zucca",
                 # post-dedup 2026-10-28: dopo la fusione dei doppioni il nome risolveva su un
                 # nodo-ombra magro (es. rosmarino -> ahn_tunisian_rosemary); forzo il canonico
                 # ricco dove ora vive la chimica consolidata. La guardia ">0 composti" protegge.
                 "rosmarino": "ing-rosmarino", "barbabietola": "ai_barbabietola",
                 # mis-risoluzioni trovate nell'audit copertura 2026-10-28 (nome -> pianta sbagliata/magra):
                 "senape": "ahn_mustard",      # era ahn_garlic_mustard (altra pianta); ahn_mustard ha 21 composti
                 "carvi": "ahn_caraway",       # era ahn_lippia_carviodora (1); caraway corretto
                 "sommacco": "ai_sommacco",    # era ahn_rhus_cotinus_leaf (1); ai_sommacco ha 18 composti
                 # pasticceria 2026-10-29: ricotta (siero) e' prodotto diverso da ahn_cottage_cheese
                 # (cagliata); forzo il nodo proprio con la firma ricercata (Bergamaschi 2018)
                 "ricotta": "ing-ricotta"}
    _ov = _OVERRIDE.get(ing)
    if _ov:
        cur.execute(
            """SELECT n.id, n.name, COUNT(e.to_id) nc
               FROM nodes n LEFT JOIN edges e ON e.from_id=n.id AND e.relation='contiene_composto'
               WHERE n.id=%s GROUP BY n.id, n.name""", (_ov,))
        r = cur.fetchone()
        if r and (r[2] or 0) > 0:
            return (r[0], ingrediente.strip())

    # 1) alias diretto -> ahn_<name>, se esiste e ha composti
    alias = _ALIAS.get(ing)
    if alias:
        cur.execute(
            """SELECT n.id, n.name, COUNT(e.to_id) nc
               FROM nodes n LEFT JOIN edges e ON e.from_id=n.id AND e.relation='contiene_composto'
               WHERE n.id = %s GROUP BY n.id, n.name""",
            ("ahn_" + alias,),
        )
        r = cur.fetchone()
        if r and (r[2] or 0) > 0:
            return (r[0], ingrediente.strip())

    # 1.6) PLURALE -> SINGOLARE esatto, PRIMA della LIKE greedy di sotto. Senza questo
    #      "pomodori" (LIKE %pomodori%) pescava "pomodori secchi" invece di "pomodoro".
    #      Solo parola singola e solo match ESATTO su nome/id (sicuro).
    if " " not in ing:
        for sing in _singolari_it(ing):
            if sing == ing:
                continue
            cur.execute(
                r"""SELECT n.id, n.name, COUNT(e.to_id) nc
                    FROM nodes n LEFT JOIN edges e ON e.from_id=n.id AND e.relation='contiene_composto'
                    WHERE n.type IN ('Ingrediente','Prodotto')
                      AND (n.data->>'visibility') IS DISTINCT FROM 'hidden'
                      AND (LOWER(n.name) = %s OR LOWER(n.id) = %s)
                    GROUP BY n.id, n.name
                    HAVING COUNT(e.to_id) > 0
                    ORDER BY (n.id LIKE 'ing-%%') DESC, nc DESC, LENGTH(n.name) ASC
                    LIMIT 1""",
                (sing, "ing-" + _slug_ing(sing)),
            )
            r = cur.fetchone()
            if r:
                return (r[0], r[1])

    # 2) ricerca per nome/id, preferendo: non-preparato, canonico ahn_, match esatto, piu' ricco.
    cur.execute(
        r"""
        SELECT n.id, n.name,
               (CASE WHEN (n.id ~ %s) THEN 1 ELSE 0 END) AS prep,
               (CASE WHEN n.id LIKE 'ahn_%%' THEN 0 ELSE 1 END) AS noncanon,
               (CASE WHEN LOWER(n.name) = %s THEN 0 ELSE 1 END) AS nonexact,
               COUNT(e.to_id) AS nc
        FROM nodes n
        LEFT JOIN edges e ON e.from_id = n.id AND e.relation = 'contiene_composto'
        WHERE n.type IN ('Ingrediente','Prodotto')
          AND (n.data->>'visibility') IS DISTINCT FROM 'hidden'
          AND (LOWER(n.name) = %s OR LOWER(n.name) LIKE %s OR LOWER(n.id) = %s)
        GROUP BY n.id, n.name
        HAVING COUNT(e.to_id) > 0
        ORDER BY prep ASC, noncanon ASC, nonexact ASC, nc DESC, LENGTH(n.name) ASC
        LIMIT 1
        """,
        (_PREP_RX, ing, ing, f"%{ing}%", "ahn_" + ing.replace(" ", "_")),
    )
    r = cur.fetchone()
    if r:
        return (r[0], ingrediente.strip())

    # 3) fallback: nessun nodo con composti (es. melanzana, pochi volatili). Prendo comunque il
    #    miglior match, così la TRADIZIONE si vede lo stesso. base_aromatica tornerà vuota, onesto.
    cur.execute(
        """SELECT n.id, n.name FROM nodes n
           WHERE n.type IN ('Ingrediente','Prodotto')
             AND (n.data->>'visibility') IS DISTINCT FROM 'hidden'
             AND (LOWER(n.name) = %s OR LOWER(n.name) LIKE %s OR LOWER(n.id) = %s)
           ORDER BY (LOWER(n.name) = %s) DESC, LENGTH(n.name) ASC
           LIMIT 1""",
        (ing, f"%{ing}%", "ahn_" + ing.replace(" ", "_"), ing),
    )
    r = cur.fetchone()
    if r:
        return (r[0], ingrediente.strip())

    # 4) RICERCA CHE PERDONA: il nome cercato e' una FRASE che contiene il nodo
    #    ("funghi cardoncelli" -> "cardoncelli", "melanzane lunghe" -> "melanzana").
    #    Il resolver sopra fa LIKE %termine%: trova nodi che CONTENGONO il termine, non il
    #    contrario. Qui provo sotto-frasi del termine come nomi di nodo, SOLO match esatto
    #    su nome o id (niente fuzzy: un nodo sbagliato e' peggio di nessuno). Singolarizzo
    #    il plurale italiano (melanzane->melanzana, funghi->fungo).
    for cand in _candidati_forgiving(ing):
        if cand == ing:
            continue  # gia' provato sopra
        cur.execute(
            r"""SELECT n.id, n.name,
                       (CASE WHEN n.id LIKE 'ahn_%%' THEN 0 ELSE 1 END) AS noncanon,
                       COUNT(e.to_id) AS nc
                FROM nodes n
                LEFT JOIN edges e ON e.from_id = n.id AND e.relation = 'contiene_composto'
                WHERE n.type IN ('Ingrediente','Prodotto')
                  AND (n.data->>'visibility') IS DISTINCT FROM 'hidden'
                  AND (LOWER(n.name) = %s OR LOWER(n.id) = %s)
                GROUP BY n.id, n.name
                ORDER BY (COUNT(e.to_id) > 0) DESC, noncanon ASC, nc DESC, LENGTH(n.name) ASC
                LIMIT 1""",
            (cand, "ing-" + _slug_ing(cand)),
        )
        r = cur.fetchone()
        if r:
            # mostra il nome REALE del nodo trovato (trasparente: cosa ho abbinato)
            return (r[0], r[1])
    return None


# parole-categoria generiche da scartare in testa a una frase ("funghi cardoncelli")
_GENERICI_TESTA = {"funghi", "fungo", "fiori", "fiore", "foglie", "foglia", "semi", "seme",
                   "germogli", "germoglio", "cime", "cima", "radice", "radici", "polvere",
                   "salsa", "crema", "purea", "filetto", "filetti", "polpa", "scorza", "buccia"}
_STOP_FORGIVING = {"di", "del", "della", "dei", "delle", "al", "alla", "con", "e", "la", "il",
                   "lo", "gli", "le", "un", "una", "in", "da"}


def _slug_ing(s):
    import re as _re
    return _re.sub(r"[^a-z0-9]+", "-", (s or "").strip().lower()).strip("-")


def _singolari_it(w):
    """Varianti al singolare per una parola italiana al plurale (grezzo ma sicuro)."""
    out = []
    if len(w) > 4 and w.endswith("e"):
        out.append(w[:-1] + "a")   # melanzane->melanzana, zucchine->zucchina, patate->patata
    if len(w) > 4 and w.endswith("i"):
        out.append(w[:-1] + "o")   # funghi->fungo, porcini->porcino, friarielli->friariello
        out.append(w[:-1] + "e")   # casi rari (-i->-e)
    return out


def _candidati_forgiving(ing):
    """Sotto-frasi del termine cercato da provare come nome di nodo, dalla piu' specifica.
    Include le varianti al singolare. Conservativo: niente fuzzy, solo candidati whole-word."""
    parole = [p for p in ing.split() if p]
    cand = []
    def _add(x):
        x = x.strip()
        if x and x not in _STOP_FORGIVING and x not in cand:
            cand.append(x)
    testa_generica = bool(parole) and parole[0] in _GENERICI_TESTA
    if testa_generica and len(parole) > 1:
        # "funghi cardoncelli" -> "cardoncelli": tolgo la categoria, NON riduco oltre
        # (evita "fiori di zucca" -> "zucca", che sarebbe un nodo sbagliato)
        _add(" ".join(parole[1:]))
    elif len(parole) > 1:
        # genitivo/qualificatore vero ("petto di pollo" -> "pollo"): scansione a destra
        for i in range(len(parole) - 1, -1, -1):
            _add(" ".join(parole[i:]))
    # prima parola da sola ("melanzane lunghe" -> "melanzane")
    if parole:
        _add(parole[0])
    # singolari di ogni singola parola non-stop (melanzane->melanzana, pomodori->pomodoro)
    for p in parole:
        if p not in _STOP_FORGIVING:
            for s in _singolari_it(p):
                _add(s)
    return cand


# Soglie GLOBALI di forza del legame molecolare (percentile sull'intero grafo, NON relative al
# singolo ingrediente). Calibrate 2026-10-26 su 30 ingredienti comuni / 291 legami base_aromatica:
# distribuzione score min=0.29 mediana=1.25 p85=1.73 max=4.32. Dicono quanto il legame CHIMICO e'
# forte/raro, NON quanto l'abbinamento piace in cucina: quello si valida al banco. Provvisorie,
# da ricalibrare quando ci saranno prove reali (vedi briefing OpenAI 2026-10-26, punti 2 e 7).
_BANDA_MARCATO = 1.727
_BANDA_MODERATO = 1.247

# Un profilo e' "magro" quando produce TROPPI POCHI LEGAMI (non quando ha pochi composti:
# la melanzana ha 5 composti ma 8 legami veri, e' ricca). Sotto 2 legami il grafo mostrerebbe
# un legame solo (spesso assurdo: cardoncelli->sgombro) o nulla -> il frontend mostra invece
# uno stato onesto "profilo in costruzione". Tarabile. Il conteggio composti resta solo
# informativo nella card.
_SOGLIA_LEGAMI_MAGRO = 2


def _banda_molecolare(score):
    """Banda descrittiva della forza del legame molecolare, su scala globale del grafo.
    Non e' un voto sull'abbinamento. Pura."""
    if score >= _BANDA_MARCATO:
        return "marcato"
    if score >= _BANDA_MODERATO:
        return "moderato"
    return "debole"


def _origine_composto(info, base_ai=False):
    """Origine di un composto dell'ingrediente base, dall'arco contiene_composto (pura).
    Il dataset Matter scrive stato da_fonte/derivato/stimato con la fonte; Ahn e i composti
    generati dall'AI hanno l'arco vuoto: si distinguono solo dal nodo (ai_*)."""
    info = info if isinstance(info, dict) else {}
    stato = str(info.get("stato") or "").strip().lower()
    if stato == "da_fonte" and info.get("fonte"):
        return ORIGINE_FONTE
    if stato == "derivato":
        return ORIGINE_EREDITATO
    if stato == "stimato":
        return ORIGINE_STIMATO
    if base_ai:
        return ORIGINE_AI
    return ORIGINE_NON_REG


def _base_aromatica(cur, ing_id, base_nome, limit=12, min_shared=3, pool=200):
    """Criterio 1: ingredienti che condividono composti volatili reali.
    - solo partner INGREDIENTE canonico (niente nodi 'Prodotto' = varianti/tagli che copiano la chimica);
    - COUNT(DISTINCT): il grafo ha archi doppi;
    - RANKING PESATO PER RARITA' (IDF): ogni composto condiviso pesa ln(N/df), dove df = in quanti
      ingredienti compare. Un composto in 1500 ingredienti (volatile verde generico) pesa ~0; uno in
      5 e' caratterizzante e pesa tanto. Il conteggio grezzo e la sola normalizzazione lasciavano gli
      HUB (te', birra) in cima perche' condividono TANTI composti COMUNI. L'IDF li uccide: condividere
      roba che sta in tutto non vale niente. Poi si normalizza per sqrt(profilo_A*profilo_B).
    - 'composti' mostra i condivisi piu' RARI (i caratterizzanti), non i primi per id.
    - filtro firma aromatica: stessa firma di composti rari = stessa famiglia -> max 2."""
    cur.execute(
        "SELECT COUNT(DISTINCT to_id) FROM edges WHERE from_id=%s AND relation='contiene_composto'",
        (ing_id,))
    nA = int((cur.fetchone() or [0])[0]) or 1
    cur.execute(
        r"""
        WITH df AS (
            SELECT to_id AS comp, COUNT(DISTINCT from_id)::float AS d
            FROM edges WHERE relation='contiene_composto' GROUP BY to_id
        ),
        ntot AS (SELECT GREATEST(COUNT(DISTINCT from_id),2)::float AS n
                 FROM edges WHERE relation='contiene_composto'),
        cc AS (
            SELECT from_id, COUNT(DISTINCT to_id) AS n
            FROM edges WHERE relation='contiene_composto' GROUP BY from_id
        ),
        shared AS (
            SELECT DISTINCT n.name AS pname, b.to_id AS comp, cc.n AS nb
            FROM edges a
            JOIN edges b ON a.to_id = b.to_id AND b.relation = 'contiene_composto'
            JOIN nodes n ON n.id = b.from_id
            JOIN cc ON cc.from_id = n.id
            WHERE a.from_id = %s AND a.relation = 'contiene_composto'
              AND b.from_id <> %s
              AND n.type = 'Ingrediente'
              AND n.padre_ahn_id IS NULL
              AND (n.data->>'visibility') IS DISTINCT FROM 'hidden'
              AND n.name NOT LIKE '%%\_%%'
              AND LOWER(n.name) NOT LIKE LOWER(%s)
        )
        SELECT s.pname,
               COUNT(*) AS shared,
               MAX(s.nb) AS nb,
               ( SUM( ln( (SELECT n FROM ntot) / GREATEST(df.d,1) ) )
                 / sqrt(%s::float * MAX(s.nb)) ) AS score,
               (array_agg(s.comp ORDER BY df.d ASC))[1:16] AS rare_comps
        FROM shared s JOIN df ON df.comp = s.comp
        GROUP BY s.pname
        HAVING COUNT(*) >= %s
        ORDER BY score DESC, shared DESC, s.pname ASC
        LIMIT %s
        """,
        (ing_id, ing_id, f"%{base_nome}%", nA, min_shared, pool),
    )
    rows = cur.fetchall()
    if not rows:
        return []
    out = []
    firma_count = {}
    tutti_ids = set()
    for name, shared, nb, score, rare_comps in rows:
        ids = list(rare_comps or [])
        firma = tuple(sorted(ids[:6])[:5])  # chiave-famiglia sui 6 piu' rari (invariata col pool piu' ampio)
        if firma and firma_count.get(firma, 0) >= 2:
            continue  # stessa firma = stessa famiglia -> max 2
        firma_count[firma] = firma_count.get(firma, 0) + 1
        banda = _banda_molecolare(float(score))
        out.append({
            "ingrediente": name,
            "criterio": "base_aromatica",
            "_ids": ids,
            "_shared": int(shared),
            "evidenza": {"composti_condivisi": int(shared), "profilo_partner": int(nb),
                         "indice_rarita": round(float(score), 3)},
            "robustezza": banda,
        })
        tutti_ids.update(ids)
        if len(out) >= limit:
            break
    # ARGOMENTO del legame: odore, ruolo e fonte di ogni composto condiviso, presi dall'arco
    # dell'ingrediente BASE verso il composto (il descrittore dipende dall'ingrediente). Dove c'e'
    # il dato curato (proprietario, da_fonte) esce odore+fonte; dove c'e' solo Ahn resta il solo
    # nome -> quella differenza E' la provenienza, onesta e automatica. Una query sola per tutti.
    dett = {}
    if tutti_ids:
        cur.execute(
            """SELECT to_id, data->>'descrittore', data->>'ruolo', data->>'fonte', data->>'stato'
               FROM edges WHERE from_id=%s AND relation='contiene_composto' AND to_id = ANY(%s)""",
            (ing_id, list(tutti_ids)))
        for riga in cur.fetchall():
            cid, odore, ruolo, fonte = riga[0], riga[1], riga[2], riga[3]
            stato = riga[4] if len(riga) > 4 else None
            dett[cid] = {"odore": odore, "ruolo": ruolo, "fonte": fonte, "stato": stato}
    base_ai = str(ing_id or "").startswith("ai_")   # nodo creato dall'AI (aggiungi_ingrediente)
    for r in out:
        ids = r.pop("_ids", [])
        shared = r.pop("_shared", 0)
        # il grafo ha nodi-composto DUPLICATI (stesso composto, id diversi) -> dedup per NOME,
        # tenendo il primo per rarita'; ma se un omonimo piu' avanti ha l'odore curato, prendo quello.
        per_nome, ordine = {}, []
        for c in ids:
            nm = _nome_composto(c)
            if nm.strip().lower() in _ACIDI_NON_VOLATILI:   # non volatili: non sono aroma
                continue
            info = dett.get(c) or {}
            if nm not in per_nome:
                per_nome[nm] = {"nome": nm, "odore": info.get("odore"),
                                "ruolo": info.get("ruolo"), "fonte": info.get("fonte"),
                                "origine": _origine_composto(info, base_ai)}
                ordine.append(nm)
            elif not per_nome[nm]["odore"] and info.get("odore"):
                per_nome[nm].update({"odore": info.get("odore"), "ruolo": info.get("ruolo"),
                                     "fonte": info.get("fonte"),
                                     "origine": _origine_composto(info, base_ai)})
        tutti_dett = [per_nome[nm] for nm in ordine]
        # priorita' all'ARGOMENTO leggibile: prima i composti di cui sappiamo l'odore (le firme
        # dell'ingrediente base), poi gli altri per rarita'. Restano tutti composti DAVVERO
        # condivisi: cambia solo l'ordine di presentazione, al massimo 6 in scheda.
        con_odore = [d for d in tutti_dett if d["odore"]]
        senza = [d for d in tutti_dett if not d["odore"]]
        dettaglio = (con_odore + senza)[:6]
        nomi = [d["nome"] for d in dettaglio]
        r["evidenza"]["composti_dettaglio"] = dettaglio
        r["evidenza"]["composti_caratterizzanti"] = nomi
        # origine dei composti mostrati (conteggio per codice) e del profilo del centro
        _conta = {}
        for d in dettaglio:
            _conta[d["origine"]] = _conta.get(d["origine"], 0) + 1
        r["evidenza"]["origine_composti"] = _conta
        if base_ai:
            r["evidenza"]["composti_centro_ai"] = True
        r["perche"] = ("condivide composti caratterizzanti"
                       + (f" — {', '.join(nomi[:3])} (e altri, {shared} in tutto)" if nomi
                          else f" — {shared} composti"))
    return out


def _classifica_tradizione(edge_data):
    """ONESTA' DEI DATI (funzione pura, testabile senza DB).
    Distingue un accostamento tradizionale DOCUMENTATO (da fonte reale: ricette vere)
    da una PROPOSTA AI (da verificare). Non spacciare mai un'invenzione per un dato.

    Input: `edge_data` = il JSONB `data` dell'arco (dict) o None. Campi possibili:
      piatto, da_ricette (int), confidenza, tradizione, verificato (bool), fonte.
    Output: dict con evidenza/provenienza/perche ONESTI.
      - DOCUMENTATO: da_ricette presente e >= 2, e NON (verificato is False o fonte=="ai_validato").
      - PROPOSTA: fonte=="ai_validato" OPPURE verificato is False OPPURE nessun segnale di ricette reali.
    MAI la parola "documentato" per un arco AI.
    """
    d = edge_data if isinstance(edge_data, dict) else {}
    piatto = d.get("piatto")
    da_ricette = d.get("da_ricette")
    verificato = d.get("verificato")
    fonte = d.get("fonte")

    # segnale di ricette reali: da_ricette intero >= 2
    try:
        n_ricette = int(da_ricette) if da_ricette is not None else None
    except (TypeError, ValueError):
        n_ricette = None
    ha_ricette = n_ricette is not None and n_ricette >= 2

    is_ai = (fonte == "ai_validato") or (verificato is False)
    documentato = ha_ricette and not is_ai

    evidenza = {"tipo": "documentato" if documentato else "proposta",
                # origine (25/12): fonte = da ricette reali; stima_ai = arco marcato AI;
                # altrimenti l'arco non dice da dove viene (non lo si indovina)
                "origine": ("fonte" if documentato else ("stima_ai" if is_ai else "non_registrata"))}
    if piatto:
        evidenza["piatto"] = piatto
    if n_ricette is not None:
        evidenza["da_ricette"] = n_ricette

    suffisso_piatto = f": {piatto}" if piatto else ""
    if documentato:
        provenienza = "da fonte"
        perche = f"accostamento tradizionale da {n_ricette} ricette{suffisso_piatto}"
    else:
        provenienza = "proposta"
        perche = f"accostamento proposto, da verificare{suffisso_piatto}"

    return {"evidenza": evidenza, "provenienza": provenienza, "perche": perche}


def _tradizione(cur, ing_id, limit=6):
    """Criterio 4: accostamenti tradizionali. Etichettati come CULTURA, non come chimica.
    ONESTA' DEI DATI: distingue gli archi DOCUMENTATI (da ricette reali) dalle PROPOSTE AI
    (da verificare) leggendo il `data` dell'arco — mai spacciare un'invenzione per un dato."""
    out = []
    try:
        cur.execute(
            r"""
            SELECT DISTINCT n.name, e.data
            FROM edges e
            JOIN nodes n ON n.id = e.to_id
            WHERE e.from_id = %s AND e.relation = 'abbinamento_tradizionale'
              AND (n.data->>'visibility') IS DISTINCT FROM 'hidden'
              AND n.name NOT LIKE '%%\_%%'
            LIMIT %s
            """,
            (ing_id, limit),
        )
        for (name, edata) in cur.fetchall():
            d = edata if isinstance(edata, dict) else (json.loads(edata) if edata else {})
            cls = _classifica_tradizione(d)
            out.append({
                "ingrediente": name,
                "criterio": "tradizione",
                "evidenza": cls["evidenza"],
                "provenienza": cls["provenienza"],
                "robustezza": None,
                "perche": cls["perche"],
            })
    except Exception:
        pass
    return out


# ORIGINE di una relazione (abbinamenti-origine 25/12, principio del revisore: l'interfaccia
# distingue sempre dato da fonte, dato ereditato, relazione stimata dall'AI, informazione non
# disponibile). Codici brevi, uguali per contrasto, tradizione e composti; le etichette
# IT/EN/ES stanno nelle pagine.
#   fonte          = dato da fonte (tradizione: da >= 2 ricette; composto: stato da_fonte)
#   a_mano         = elenco scritto a mano da Matter, senza fonte pubblicata
#   stima_ai       = relazione stimata dall'AI
#   ereditato      = dato ereditato da un altro ingrediente (composto: stato derivato)
#   stimato        = valore stimato (composto: stato stimato)
#   non_registrata = l'arco non dice da dove viene
ORIGINE_FONTE, ORIGINE_A_MANO, ORIGINE_AI = "fonte", "a_mano", "stima_ai"
ORIGINE_EREDITATO, ORIGINE_STIMATO, ORIGINE_NON_REG = "ereditato", "stimato", "non_registrata"


# PERCHE' SCRITTI A MANO NASCOSTI (verdetto del revisore 25/12 su #853: «NASCONDERE. Non
# correggere con spiegazioni improvvisate»). Sono i testi che /admin/amplia-contrasto scrive
# negli archi; qui si tolgono dalla VISUALIZZAZIONE (pagine e API pubbliche) finche' non ci
# saranno fonti e motivazioni difendibili. Il dato nel DB non si tocca, la relazione di
# contrasto resta elencata con la sua origine; si toglie solo la spiegazione.
# Chiave = `tipo` dell'arco; il testo serve a riconoscerlo anche dove il `tipo` manca.
PERCHE_CONTRASTO_NASCOSTI = {
    "piccante_bilancia_dolce": {
        "motivo": "affermazione sui recettori TRPV1 senza fonte: segnalata come errata dal revisore",
        "testo": "Gli zuccheri saturano i recettori TRPV1 e riducono la percezione del piccante "
                 "senza spegnere l'aroma.",
    },
    "amaro_pulisce_grasso": {
        "motivo": "affermazione sulla secrezione biliare senza fonte: segnalata come errata dal revisore",
        "testo": "I composti amari stimolano la secrezione biliare e puliscono la persistenza dei "
                 "grassi densi.",
    },
    "umami_esalta_sapidita": {
        "motivo": "parla di glutammato e sodio, non spiega il vettore umami/acido",
        "testo": "L'acido glutammico agisce in sinergia col sodio, amplificando la sapidità percepita.",
    },
}


def _norm_testo(s):
    return " ".join(str(s or "").split()).lower()


_TESTI_NASCOSTI = {_norm_testo(v["testo"]) for v in PERCHE_CONTRASTO_NASCOSTI.values()}


def perche_contrasto_nascosto(d=None, testo=None):
    """True se il perche' (dell'arco `d`, o il `testo` dato) e' nella lista di esclusione.
    Per tipo dell'arco o per testo esatto (spazi e maiuscole a parte). Funzione pura."""
    d = d if isinstance(d, dict) else {}
    if str(d.get("tipo") or "").strip().lower() in PERCHE_CONTRASTO_NASCOSTI:
        return True
    t = _norm_testo(testo if testo is not None else d.get("perche"))
    return bool(t) and t in _TESTI_NASCOSTI


def _origine_arco_contrasto(d):
    """Origine di UN arco abbinamento_contrasto dal suo `data` (funzione pura).
    Valori scritti dal codice: build_ingredient_graph -> fonte 'stima_AI' / stato 'stimato_AI';
    /admin/amplia-contrasto -> fonte 'dataset Matter Lab (vettori estesi)' con un `perche`
    scritto a mano. Tutto il resto -> non registrata (mai indovinata)."""
    d = d if isinstance(d, dict) else {}
    fonte = str(d.get("fonte") or "").strip().lower()
    stato = str(d.get("stato") or "").strip().lower()
    if fonte == "stima_ai" or stato == "stimato_ai":
        return ORIGINE_AI
    if fonte.startswith("dataset matter lab"):
        return ORIGINE_A_MANO
    return ORIGINE_NON_REG


def _contrasto(cur, ing_id, limit=6):
    """Criterio: contrasto (archi abbinamento_contrasto, bidirezionali).
    NON l'euristica fisico-chimica (quella richiede dati grassi/ph/amaro oggi non popolati).
    ONESTA' DEI DATI: gli archi vengono in parte da una stima AI (build_ingredient_graph,
    fonte stima_AI) e in parte da elenchi scritti a mano (/admin/amplia-contrasto, con un
    perche' scritto). Dal 25/12 si legge e.data: ogni contrasto porta la sua origine e, se
    scritto a mano, il suo perche'. Stessi partner di prima (una riga per nome, stesso limite;
    ORDER BY nome rende esplicito l'ordine che il DISTINCT di prima dava di fatto, alfabetico):
    cambia solo cio' che si dice di ognuno. Il perche' generato dall'AI non si mostra."""
    out = []
    try:
        cur.execute(
            r"""
            SELECT n.name, json_agg(e.data)
            FROM edges e
            JOIN nodes n ON n.id = CASE WHEN e.from_id = %s THEN e.to_id ELSE e.from_id END
            WHERE (e.from_id = %s OR e.to_id = %s) AND e.relation = 'abbinamento_contrasto'
              AND n.id <> %s
              AND n.type IN ('Ingrediente', 'Prodotto')
              AND (n.data->>'visibility') IS DISTINCT FROM 'hidden'
              AND n.name NOT LIKE '%%\_%%'
            GROUP BY n.name
            ORDER BY n.name
            LIMIT %s
            """,
            (ing_id, ing_id, ing_id, ing_id, limit),
        )
        for riga in cur.fetchall():
            name = riga[0]
            archi = riga[1] if len(riga) > 1 else None
            if isinstance(archi, str):
                try:
                    archi = json.loads(archi)
                except Exception:
                    archi = None
            lista = []
            for d in (archi if isinstance(archi, list) else []):
                if isinstance(d, str):
                    try:
                        d = json.loads(d)
                    except Exception:
                        d = {}
                lista.append(d if isinstance(d, dict) else {})
            origini, perche_mano, nascosto = [], None, False
            for d in lista:
                o = _origine_arco_contrasto(d)
                if o not in origini:
                    origini.append(o)
                if o == ORIGINE_A_MANO and str(d.get("perche") or "").strip():
                    if perche_contrasto_nascosto(d):
                        nascosto = True          # verdetto 25/12: non si mostra (lista sopra)
                    elif not perche_mano:
                        perche_mano = str(d.get("perche")).strip()
            if not origini:
                origini = [ORIGINE_NON_REG]
            # ordine fisso: prima cio' che ha un perche' scritto, poi la stima, poi il resto
            _ord = {ORIGINE_A_MANO: 0, ORIGINE_AI: 1, ORIGINE_NON_REG: 2}
            origini.sort(key=lambda o: _ord.get(o, 3))
            evidenza = {"tipo": "qualitativo", "origine": origini[0], "origini": origini}
            if perche_mano:
                evidenza["perche_a_mano"] = perche_mano
                perche = "contrasto scritto a mano da Matter, senza fonte citata: " + perche_mano
            elif nascosto and origini[0] == ORIGINE_A_MANO:
                evidenza["perche_nascosto"] = True
                perche = ("contrasto scritto a mano da Matter, senza fonte citata: spiegazione "
                          "ritirata in attesa di una fonte, da verificare al banco")
            elif origini[0] == ORIGINE_AI:
                perche = "contrasto stimato dall'AI, da verificare al banco"
            else:
                perche = "contrasto qualitativo, origine non registrata: da verificare al banco"
            out.append({
                "ingrediente": name,
                "criterio": "contrasto",
                "evidenza": evidenza,
                "provenienza": origini[0],
                "robustezza": None,
                "perche": perche,
            })
    except Exception:
        pass
    return out


def _struttura_gusto(cur, ing_id, ing_nome, limite_asse=5, tetto=6):
    """Criterio 1: struttura del gusto. Relazione fisiologica di BILANCIAMENTO, direzionale
    e dichiarata: '<centro> e' <asse> <v> -> serve <asse_bil>; <partner> e' <asse_bil> <v>'.
    Non promette bonta' (un acido non e' buon partner di OGNI grasso) e non inventa nulla:
    se il centro non ha profilo gusto, zero relazioni. Riusa _BILANCIA + _alti_in_asse."""
    import json as _json
    try:
        cur.execute("SELECT data FROM nodes WHERE id=%s", (ing_id,))
        row = cur.fetchone()
    except Exception:
        return []
    if not row:
        return []
    dd = row[0] if isinstance(row[0], dict) else (_json.loads(row[0]) if row[0] else {})
    prop = dd.get("proprieta") or {}

    def _num(k):
        v = prop.get(k)
        return float(v) if isinstance(v, (int, float)) else None

    dominanti = sorted(
        [(a, _num(a)) for a in ("grasso", "acido", "dolce", "salato", "amaro", "umami")
         if _num(a) is not None and _num(a) >= 6.0],
        key=lambda t: -t[1])
    out, visti, visti_fam = [], set(), set()
    for asse, val in dominanti:
        for serve in _BILANCIA.get(asse, []):
            presi = 0
            # pesco largo e poi COLLASSO le varianti di famiglia (zucchero / a velo /
            # semolato -> uno solo) e cappo a 2 per asse bilanciante: niente muro di zuccheri.
            for p in _alti_in_asse(cur, serve, ing_id, soglia=6.0, limite=limite_asse * 3):
                nm = p["ingrediente"]
                key = nm.strip().lower()
                if not key or "_" in nm or key in visti:
                    continue
                fam = _chiave_famiglia(nm)
                if fam in visti_fam:
                    continue
                visti.add(key)
                visti_fam.add(fam)
                out.append({
                    "ingrediente": nm,
                    "criterio": "struttura_gusto",
                    "evidenza": {"asse_centro": asse, "valore_centro": round(val, 1),
                                 "asse_bilanciante": serve, "valore_partner": p["valore"]},
                    "robustezza": None,
                    "perche": (f"{ing_nome} e' {asse} {round(val, 1)}: per bilanciare serve {serve}, "
                               f"e {nm} e' {serve} {p['valore']} — equilibrio di struttura, da provare al banco"),
                })
                presi += 1
                if len(out) >= tetto:
                    return out
                if presi >= 2:
                    break
    return out


# NOTA (3d, dietrofront verificato sui dati): i "sostituti" NON sono calcolabili dai soli composti
# aromatici. Test live: pomodoro -> te nero/patate (senza senso), parmigiano -> vuoto (ahn_parmesan ha
# 6 composti). La sostituibilita' richiede il RUOLO/categoria (acido/grasso/struttura), dato oggi assente.
# sostituti resta nel gruppo bloccato-dai-dati (vedi PULIZIA-BACKEND-DIARIO / mappa dati).


# --- RAGGRUPPAMENTO PER FAMIGLIA (rilevanza della sola base_aromatica) -----------
# PROBLEMA REALE: la base_aromatica di un agrume (es. "limone") tornava affogata di
# varieta' quasi-duplicate dello stesso ingrediente — lime, lime kaffir, lime italiano,
# lime messicano, arancia, arancia della California, arancia israeliana, arancia scimmia...
# Il filtro _pulisci_abbinamenti cappa le famiglie note (_FAMIGLIA) ma riconosce solo i
# nomi canonici ("lime", "arancia"): i regionalismi/varieta' NON mappati gli sfuggono.
# Un professionista vuole leggere "lime, arancia, mandarino, pompelmo", non venti
# regionalismi della stessa famiglia.
#
# CRITERIO (puro, dichiarato, CONSERVATIVO — vedi tesi ONESTA' DEI DATI):
#   1) La CHIAVE DI FAMIGLIA di un partner e' la sua PRIMA PAROLA SIGNIFICATIVA
#      (minuscola, senza punteggiatura; eventuali articoli/preposizioni iniziali saltati).
#        "arancia della California", "arancia israeliana", "arancia scimmia" -> "arancia"
#        "lime", "lime kaffir", "lime italiano", "lime messicano"            -> "lime"
#   2) ECCEZIONE "X di Y" (conservativa, allarga la chiave => accorpa di MENO): se dopo la
#      testa c'e' SUBITO un complemento con "di"/"d'" ("olio di oliva", "succo di limone"),
#      la chiave include anche la parola del complemento ("olio oliva", "succo limone").
#      Li' la "Y" e' l'identita' vera dell'ingrediente, non un regionalismo: accorparli
#      nasconderebbe un ingrediente DIVERSO. I qualificatori regionali ("della", "al",
#      "delle"...) NON attivano l'eccezione: "arancia della California" resta "arancia".
#   3) Di ogni famiglia si tiene UN SOLO rappresentante: prima il nome piu' SEMPLICE
#      (meno parole: "lime" batte "lime kaffir", "arancia" batte "arancia israeliana");
#      a parita' di parole, composti_condivisi piu' alto; poi robustezza piu' alta
#      (Alta>Media>Esplorativa); poi il primo apparso (lista gia' per rilevanza decrescente).
#   4) Se due partner NON condividono la chiave, restano ENTRAMBI. Meglio un duplicato di
#      troppo che nascondere un ingrediente legittimo e diverso. Nessuna blacklist, nessuno
#      stemming aggressivo: "mandarino" e "satsuma" (parole diverse) NON vengono accorpati
#      — decidere che sono "la stessa cosa" e' un giudizio che spetta a Michele a mano.
# Agisce SOLO su base_aromatica (tradizione/contrasto non passano di qui) e NON cambia la
# forma del JSON: cambiano solo QUALI partner compaiono e il conteggio relativo.

import re as _re_fam

# articoli/preposizioni da saltare per trovare la "testa" (prima parola significativa)
_FAM_STOP = {
    "il", "lo", "la", "i", "gli", "le", "l", "un", "uno", "una",
    "di", "del", "dello", "della", "dei", "degli", "delle", "d",
    "al", "allo", "alla", "ai", "agli", "alle", "dal", "dalla",
    "e", "con", "in", "da", "the", "of",
}
# connettori che introducono un complemento ESSENZIALE "X di Y" (non un regionalismo)
_FAM_DI = {"di", "d"}
# ordine di preferenza della banda molecolare a parita' di composti condivisi
_FAM_ROB_RANK = {"marcato": 3, "moderato": 2, "debole": 1}


def _parole_sig(nome):
    """Parole significative (minuscole, senza punteggiatura) di un nome, in ordine.
    Spezza anche sull'apostrofo: "d'oliva" -> ["d", "oliva"]. Funzione pura."""
    return _re_fam.findall(r"[a-zàâäèéêëìíîïòóôöùúûü]+", (nome or "").lower())


def _chiave_famiglia(nome):
    """Chiave di famiglia di un partner (vedi criterio sopra). Pura: stesso nome ->
    stessa chiave, nessun DB. Regionalismi della stessa radice -> stessa chiave;
    complementi 'X di Y' -> chiave allargata (restano distinti)."""
    tok = _parole_sig(nome)
    i = 0
    while i < len(tok) and tok[i] in _FAM_STOP:
        i += 1
    if i >= len(tok):
        # nome fatto di sole stopword (caso limite): non accorpare, usa il nome grezzo
        return (nome or "").strip().lower()
    testa = tok[i]
    # eccezione "X di Y": il complemento e' l'identita' vera -> entra nella chiave
    if i + 1 < len(tok) and tok[i + 1] in _FAM_DI:
        j = i + 2
        while j < len(tok) and tok[j] in _FAM_STOP:
            j += 1
        if j < len(tok):
            return testa + " " + tok[j]
    return testa


def _rappresentante_migliore(a, b):
    """True se 'a' e' un rappresentante migliore di 'b' per la sua famiglia:
    prima il nome piu' SEMPLICE (meno parole significative: "lime" batte "lime kaffir",
    "arancia" batte "arancia della California" — un professionista legge il nome base,
    non la varieta' esotica); a parita' di parole, piu' composti_condivisi; a parita'
    ancora, robustezza piu' alta. Pura."""
    na = len(_parole_sig(a.get("ingrediente") or ""))
    nb = len(_parole_sig(b.get("ingrediente") or ""))
    if na != nb:
        return na < nb
    ca = int(((a.get("evidenza") or {}).get("composti_condivisi")) or 0)
    cb = int(((b.get("evidenza") or {}).get("composti_condivisi")) or 0)
    if ca != cb:
        return ca > cb
    return _FAM_ROB_RANK.get(a.get("robustezza"), 0) > _FAM_ROB_RANK.get(b.get("robustezza"), 0)


def _raggruppa_famiglia(relazioni):
    """Collassa le varieta' della stessa famiglia tenendo il miglior rappresentante.
    Pura e order-preserving (riemette nell'ordine di prima comparsa di ogni famiglia,
    che e' gia' per rilevanza decrescente). Vedi criterio nel commento sopra."""
    migliore = {}   # chiave_famiglia -> relazione scelta
    pos = {}        # chiave_famiglia -> indice di prima comparsa (per l'ordine finale)
    for idx, rel in enumerate(relazioni):
        if not isinstance(rel, dict):
            continue
        chiave = _chiave_famiglia(rel.get("ingrediente") or "")
        if chiave not in migliore:
            migliore[chiave] = rel
            pos[chiave] = idx
        elif _rappresentante_migliore(rel, migliore[chiave]):
            migliore[chiave] = rel  # tengo la posizione di prima comparsa
    return [migliore[k] for k in sorted(migliore, key=lambda k: pos[k])]


def _nomi_tradotti(nomi, lang):
    """Mappa {nome_it: nome_tradotto} via data['nome_i18n'][lang]. Fallback: nome IT (non in mappa).
    Strato di LETTURA: non tocca i dati, legge solo nome_i18n gia' scritto dal worker."""
    if lang not in ("en", "es") or not nomi or not DATABASE_URL:
        return {}
    uniq = list({n for n in nomi if n})
    if not uniq:
        return {}
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("SELECT name, data->'nome_i18n'->>%s FROM nodes WHERE name = ANY(%s)",
                        (lang, uniq))
            out = {name: t for name, t in cur.fetchall() if t and str(t).strip() and t != name}
            cur.close()
        return out
    except Exception:
        return {}


def _descr_tradotti(nomi, lang):
    """Mappa {nome_it: caratteristica_tradotta} via data['caratteristica_i18n'][lang].
    Fallback: assente (il chiamante tiene il testo IT). Strato di sola LETTURA."""
    if lang not in ("en", "es") or not nomi or not DATABASE_URL:
        return {}
    uniq = list({n for n in nomi if n})
    if not uniq:
        return {}
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("SELECT name, data->'caratteristica_i18n'->>%s FROM nodes WHERE name = ANY(%s)",
                        (lang, uniq))
            out = {name: t for name, t in cur.fetchall() if t and str(t).strip()}
            cur.close()
        return out
    except Exception:
        return {}


@bp.route("/v1/criteri/<ingrediente>", methods=["GET"])
def criteri(ingrediente):
    """Relazioni di un ingrediente, per criterio, con evidenza reale. NIENTE percentuale di abbinabilita'."""
    if not DATABASE_URL:
        return jsonify({"ingrediente": ingrediente, "relazioni": [], "nota": "DB non disponibile"})
    try:
        with connessione() as conn:
            cur = conn.cursor()
            nodo = _risolvi_nodo(cur, ingrediente)
            if not nodo:
                cur.close()
                return jsonify({"ingrediente": ingrediente, "relazioni": [],
                                "non_riconosciuto": True,
                                "nota": "Ingrediente non trovato nel grafo con un profilo di composti."})
            ing_id, ing_nome = nodo
            # composti del nodo CENTRATO: sotto soglia il grafo pairing non e' affidabile
            # (3 composti -> 1 legame spesso assurdo). Serve a mostrare uno stato onesto.
            cur.execute("SELECT COUNT(*) FROM edges WHERE from_id=%s AND relation='contiene_composto'", (ing_id,))
            n_comp_centro = cur.fetchone()[0] or 0
            cur.execute(
                """SELECT c.name FROM edges e JOIN nodes c ON c.id=e.to_id
                   WHERE e.from_id=%s AND e.relation='contiene_composto'
                   ORDER BY (e.data->>'ruolo' = 'firma') DESC NULLS LAST, c.name ASC LIMIT 6""",
                (ing_id,))
            comp_centro_ex = [r[0] for r in cur.fetchall()]
            base = _base_aromatica(cur, ing_id, ing_nome)
            gusto = _struttura_gusto(cur, ing_id, ing_nome)
            trad = _tradizione(cur, ing_id)
            contr = _contrasto(cur, ing_id)
            cur.close()
        # AROMA: pulizia INTERNA al criterio (hub generici + varieta' della stessa famiglia:
        # lime*, arancia* -> un rappresentante). NON si deduplica piu' FRA criteri diversi:
        # un partner puo' ricorrere con piu' ragioni, ognuna col suo perche'.
        try:
            from routes.api import _pulisci_abbinamenti
            base = _pulisci_abbinamenti(base, campo="ingrediente", max_famiglia=3, ingrediente_base=ing_nome)
        except Exception:
            pass
        base = _raggruppa_famiglia(base)[:8]
        gusto = gusto[:8]
        magro = len(base) < _SOGLIA_LEGAMI_MAGRO
        # I QUATTRO CRITERI SONO PARI sul piano architetturale: nessuna precedenza, nessun
        # ordinamento per numero di criteri soddisfatti, nessun punteggio aggregato. Quando il
        # profilo aromatico e' magro l'aroma e' inaffidabile e lo si esclude dalle schede;
        # gli altri tre criteri (gusto, tradizione, contrasto) restano.
        criteri_attivi = ([] if magro else base) + gusto + trad + contr
        relazioni = base + gusto + trad + contr  # piatto, per compat/altri consumatori
        # UNIFICAZIONE per partner: UNA scheda per ingrediente, motivi impilati e tracciabili,
        # MAI sommati in un voto. Ordine alfabetico = neutro, non suggerisce una classifica.
        mappa, ordine = {}, []
        for r in criteri_attivi:
            nm = (r.get("ingrediente") or "").strip()
            key = nm.lower()
            if not key:
                continue
            if key not in mappa:
                mappa[key] = {"ingrediente": nm, "motivi": []}
                ordine.append(key)
            mappa[key]["motivi"].append({
                "criterio": r.get("criterio"),
                "perche": r.get("perche"),
                "evidenza": r.get("evidenza"),
                "robustezza": r.get("robustezza"),
                "provenienza": r.get("provenienza"),
            })
        partner = [mappa[k] for k in sorted(ordine, key=lambda k: mappa[k]["ingrediente"].lower())]
        # ATTRIBUZIONE (CC-BY): base_aromatica e contrasto poggiano sui composti Ahn et al. 2011,
        # rilasciato dagli autori come CC-BY-4.0 su Zenodo. La licenza RICHIEDE la citazione.
        # lingua richiesta (serve sia alle citazioni sia all'overlay nomi)
        _lang = (request.args.get("lang") or "it").lower()
        if _lang not in ("en", "es"):
            _lang = "it"
        # prefissi citazioni per lingua (il corpo bibliografico resta invariato)
        _CIT = {
            "composti": {
                "it": "Composti aromatici: ",
                "en": "Aroma compounds: ",
                "es": "Compuestos aromaticos: ",
            },
            "struttura_gusto": {
                "it": ("Struttura del gusto: bilanciamento fisiologico dai profili "
                       "gusto 0-10 (alcuni valori ancora stimati). Relazione di equilibrio, "
                       "non una promessa di bonta'."),
                "en": ("Taste structure: physiological balance from the 0-10 taste "
                       "profiles (some values still estimated). A relationship of "
                       "balance, not a promise of quality."),
                "es": ("Estructura del gusto: equilibrio fisiologico a partir de los "
                       "perfiles de sabor 0-10 (algunos valores aun estimados). Una "
                       "relacion de equilibrio, no una promesa de calidad."),
            },
            "contrasto": {
                "it": ("Contrasti: elenchi scritti a mano da Matter e stime dell'AI, senza fonte "
                       "pubblicata. L'origine e' indicata su ogni relazione."),
                "en": ("Contrasts: lists written by hand by Matter and AI estimates, with no "
                       "published source. The origin is shown on each relation."),
                "es": ("Contrastes: listas escritas a mano por Matter y estimaciones de la IA, sin "
                       "fuente publicada. El origen se indica en cada relacion."),
            },
            "tradizione": {
                "it": "Abbinamenti per tradizione: compilazione Matter (proposti, da verificare).",
                "en": "Pairings by tradition: Matter compilation (proposed, to be verified).",
                "es": "Combinaciones por tradicion: recopilacion Matter (propuestas, por verificar).",
            },
        }
        fonte = {}
        # Ahn et al. si cita solo quando si mostrano legami molecolari (25/12): i contrasti non
        # vengono da Ahn (stima AI o elenco a mano), citarlo su una rete di soli contrasti era falso.
        if not magro and base:
            fonte["composti"] = (_CIT["composti"][_lang] +
                                 "Ahn, Ahnert, Bagrow, Barabasi (2011), "
                                 "\"Flavor network and the principles of food pairing\", Scientific Reports. "
                                 "Dataset CC-BY-4.0 (Zenodo 10.5281/zenodo.11449657).")
            fonte["licenza"] = "CC-BY-4.0"
        if gusto:
            fonte["struttura_gusto"] = _CIT["struttura_gusto"][_lang]
        if trad:
            fonte["tradizione"] = _CIT["tradizione"][_lang]
        if contr:
            fonte["contrasto"] = _CIT["contrasto"][_lang]
        # strato di lettura: nomi ingredienti in EN/ES (overlay nome_i18n, fallback IT)
        if _lang in ("en", "es"):
            _nomi = [ing_nome] + [p.get("ingrediente") for p in partner] \
                    + [r.get("ingrediente") for r in relazioni]
            _tr = _nomi_tradotti(_nomi, _lang)
            if _tr:
                ing_nome = _tr.get(ing_nome, ing_nome)
                for _p in partner:
                    _p["ingrediente"] = _tr.get(_p.get("ingrediente"), _p.get("ingrediente"))
                for _r in relazioni:
                    _nm = _r.get("ingrediente")
                    if _nm:
                        _r["ingrediente"] = _tr.get(_nm, _nm)
        return jsonify({
            "ingrediente": ing_nome,
            "nodo_id": ing_id,
            "regola": "Matter mostra perche' una relazione esiste, non un voto di compatibilita'.",
            "partner": partner,
            "relazioni": relazioni,
            "conteggio": {"base_aromatica": 0 if magro else len(base), "struttura_gusto": len(gusto),
                          "tradizione": len(trad), "contrasto": len(contr)},
            "composti_centro": n_comp_centro,
            "profilo_magro": magro,
            "composti_centro_esempio": comp_centro_ex,
            "fonte": fonte,
        })
    except Exception as e:
        return _errore(e)


@bp.route("/v1/criteri/diag/<ingrediente>", methods=["GET"])
def criteri_diag(ingrediente):
    """Diagnostica: quale nodo e' stato risolto e quanti composti ha."""
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    try:
        with connessione() as conn:
            cur = conn.cursor()
            nodo = _risolvi_nodo(cur, ingrediente)
            if not nodo:
                cur.close()
                return jsonify({"ingrediente": ingrediente, "trovato": False})
            ing_id, ing_nome = nodo
            cur.execute("SELECT COUNT(*) FROM edges WHERE from_id=%s AND relation='contiene_composto'", (ing_id,))
            n_comp = cur.fetchone()[0]
            cur.execute(
                "SELECT to_id FROM edges WHERE from_id=%s AND relation='contiene_composto' LIMIT 8", (ing_id,))
            esempi = [_nome_composto(r[0]) for r in cur.fetchall()]
            cur.close()
        return jsonify({
            "cercato": ingrediente,
            "nodo_risolto": ing_id,
            "nome_mostrato": ing_nome,
            "composti_totali": n_comp,
            "composti_esempio": esempi,
        })
    except Exception as e:
        return _errore(e)


@bp.route("/v1/criteri/dedup-nodi", methods=["GET"])
def criteri_dedup_nodi():
    """DRY-RUN (solo lettura): trova i nodi-ingrediente DOPPI — stesso nome, due id diversi, entrambi
    con composti (il caso ai_/ing- che frammenta i pairing). Per ogni coppia indica il nodo canonico
    (preferisce 'ing-'), lo scarto, e quali composti dello scarto NON sono ancora sul canonico (cioe'
    cosa si perde oggi e cosa una fusione sposterebbe). NON scrive nulla. Serve a decidere la
    migrazione del grafo PRIMA di eseguirla."""
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    try:
        with connessione() as conn:
            cur = conn.cursor()
            # gruppi di nodi ingrediente/prodotto con stesso nome e >=2 id, ciascuno con composti
            cur.execute(
                """SELECT LOWER(n.name) nome, n.id,
                          COUNT(e.to_id) FILTER (WHERE e.relation='contiene_composto') nc
                   FROM nodes n
                   LEFT JOIN edges e ON e.from_id=n.id
                   WHERE n.type IN ('Ingrediente','Prodotto')
                     AND (n.data->>'visibility') IS DISTINCT FROM 'hidden'
                   GROUP BY LOWER(n.name), n.id
                   HAVING COUNT(e.to_id) FILTER (WHERE e.relation='contiene_composto') > 0""")
            per_nome = {}
            for nome, nid, nc in cur.fetchall():
                per_nome.setdefault(nome, []).append({"id": nid, "composti": nc})
            doppi = {k: v for k, v in per_nome.items() if len(v) > 1}

            piani = []
            for nome, nodi in sorted(doppi.items()):
                # canonico: preferisci id che inizia per 'ing-', poi piu' composti
                nodi_ord = sorted(nodi, key=lambda x: (0 if x["id"].startswith("ing-") else 1, -x["composti"]))
                canonico = nodi_ord[0]
                scarti = nodi_ord[1:]
                # composti del canonico (per nome)
                cur.execute(
                    """SELECT c.name FROM edges e JOIN nodes c ON c.id=e.to_id
                       WHERE e.from_id=%s AND e.relation='contiene_composto'""", (canonico["id"],))
                comp_can = {(r[0] or "").lower() for r in cur.fetchall()}
                dettaglio_scarti = []
                for s in scarti:
                    cur.execute(
                        """SELECT c.name FROM edges e JOIN nodes c ON c.id=e.to_id
                           WHERE e.from_id=%s AND e.relation='contiene_composto'""", (s["id"],))
                    comp_s = [(r[0] or "") for r in cur.fetchall()]
                    da_spostare = [x for x in comp_s if x.lower() not in comp_can]
                    # archi entranti verso lo scarto (abbinamenti che punterebbero al nodo sbagliato)
                    cur.execute("SELECT COUNT(*) FROM edges WHERE to_id=%s", (s["id"],))
                    archi_entranti = cur.fetchone()[0]
                    dettaglio_scarti.append({
                        "id": s["id"], "composti": s["composti"],
                        "composti_unici_da_spostare": da_spostare,
                        "archi_entranti_da_ricollegare": archi_entranti,
                    })
                piani.append({
                    "nome": nome,
                    "canonico": canonico["id"],
                    "composti_canonico": canonico["composti"],
                    "scarti_da_fondere": dettaglio_scarti,
                })
            cur.close()
        return jsonify({
            "modo": "DRY-RUN (solo lettura) — nessuna scrittura",
            "coppie_doppie": len(piani),
            "piani": piani,
            "nota": "Per ogni nome: 'canonico' e' il nodo da tenere (ing-), 'scarti' i doppioni. "
                    "'composti_unici_da_spostare' = chimica che OGGI vive solo sullo scarto e quindi "
                    "l'utente non vede quando la ricerca pesca il canonico (o viceversa). Una migrazione "
                    "sposterebbe questi archi sul canonico e cancellerebbe lo scarto. Esecuzione separata, "
                    "dopo revisione di questo output.",
        })
    except Exception as e:
        return _errore(e)


@bp.route("/v1/criteri/grafo-stato", methods=["GET"])
def grafo_stato():
    """Inventario reale del grafo: nodi per tipo, composti, ingredienti visibili/nascosti, archi per relazione."""
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("SELECT type, COUNT(*) FROM nodes GROUP BY type ORDER BY COUNT(*) DESC")
            nodi_per_tipo = {(t or "(senza tipo)"): n for t, n in cur.fetchall()}
            cur.execute(r"SELECT COUNT(*) FROM nodes WHERE id LIKE 'comp\_%' OR id LIKE 'pub\_%'")
            composti = cur.fetchone()[0]
            cur.execute(
                """SELECT COUNT(*) FROM nodes WHERE type IN ('Ingrediente','Prodotto')
               AND (data->>'visibility') IS DISTINCT FROM 'hidden'""")
            ing_visibili = cur.fetchone()[0]
            cur.execute(
                """SELECT COUNT(*) FROM nodes WHERE type IN ('Ingrediente','Prodotto')
               AND (data->>'visibility') = 'hidden'""")
            ing_nascosti = cur.fetchone()[0]
            cur.execute("SELECT relation, COUNT(*) FROM edges GROUP BY relation ORDER BY COUNT(*) DESC")
            archi_per_relazione = {(r or "(senza relazione)"): n for r, n in cur.fetchall()}
            # COPERTURA DATI (per la mappa-dati / moat): quanti ingredienti+prodotti hanno
            # il profilo organolettico 'proprieta' e quanti hanno almeno un composto.
            cur.execute("SELECT COUNT(*) FROM nodes WHERE type IN ('Ingrediente','Prodotto')")
            ip_totali = cur.fetchone()[0]
            cur.execute("SELECT COUNT(*) FROM nodes WHERE type IN ('Ingrediente','Prodotto') AND (data ? 'proprieta')")
            con_proprieta = cur.fetchone()[0]
            cur.execute("""SELECT COUNT(DISTINCT from_id) FROM edges
                           WHERE relation = 'contiene_composto'""")
            con_composti = cur.fetchone()[0]
            # RECUPERABILITA' composti: chi eredita da un padre Ahn (padre_ahn_id) e
            # chi e' orfano (ne' composti propri ne' padre) = i candidati-da-collegare / buchi veri.
            cur.execute("SELECT COUNT(*) FROM nodes WHERE type IN ('Ingrediente','Prodotto') AND padre_ahn_id IS NOT NULL")
            con_padre_ahn = cur.fetchone()[0]
            cur.execute("""SELECT COUNT(*) FROM nodes n
                           WHERE n.type IN ('Ingrediente','Prodotto')
                             AND n.padre_ahn_id IS NULL
                             AND NOT EXISTS (SELECT 1 FROM edges e
                                             WHERE e.from_id = n.id AND e.relation = 'contiene_composto')""")
            senza_composti_ne_padre = cur.fetchone()[0]
            cur.close()
        return jsonify({
            "nodi_per_tipo": nodi_per_tipo,
            "composti_totali": composti,
            "ingredienti_visibili": ing_visibili,
            "ingredienti_nascosti": ing_nascosti,
            "archi_per_relazione": archi_per_relazione,
            "copertura_dati": {
                "ingredienti_prodotti_totali": ip_totali,
                "con_proprieta_organolettiche": con_proprieta,
                "nodi_con_composti": con_composti,
                "con_padre_ahn_eredita": con_padre_ahn,
                "orfani_senza_composti_ne_padre": senza_composti_ne_padre,
            },
        })
    except Exception as e:
        return _errore(e)


@bp.route("/v1/criteri/orfani", methods=["GET"])
def criteri_orfani():
    """DIAGNOSTICO (strategia Ahn): ingredienti/prodotti senza composti e senza padre_ahn.
    Raggruppa per prefisso id e campiona i nomi, per classificarli (varieta' di Ahn / preparazioni /
    genuinamente nuovi) e capire cosa si recupera gratis col link al padre e cosa no."""
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute(
                r"""SELECT regexp_replace(id, '[-_].*$', '') AS pref, COUNT(*)
                    FROM nodes n
                    WHERE n.type IN ('Ingrediente','Prodotto')
                      AND n.padre_ahn_id IS NULL
                      AND NOT EXISTS (SELECT 1 FROM edges e WHERE e.from_id = n.id AND e.relation = 'contiene_composto')
                    GROUP BY pref ORDER BY COUNT(*) DESC""")
            per_prefisso = {(p or "(vuoto)"): c for p, c in cur.fetchall()}
            cur.execute(
                r"""SELECT id, name FROM nodes n
                    WHERE n.type IN ('Ingrediente','Prodotto')
                      AND n.padre_ahn_id IS NULL
                      AND NOT EXISTS (SELECT 1 FROM edges e WHERE e.from_id = n.id AND e.relation = 'contiene_composto')
                    ORDER BY n.name
                    LIMIT 120""")
            campione = [{"id": i, "nome": nm} for i, nm in cur.fetchall()]
            cur.close()
        return jsonify({"per_prefisso_id": per_prefisso, "campione_nomi": campione, "n_campione": len(campione)})
    except Exception as e:
        return _errore(e)


@bp.route("/v1/criteri/orfani-match", methods=["GET"])
def criteri_orfani_match():
    """DRY-RUN (strategia Ahn): per ogni orfano prova ad agganciarlo a un nodo con composti (futuro
    padre_ahn). NON scrive niente. Salta i chimici mis-tipati. Mostra cosa collegherebbe e cosa no,
    coi conteggi per bucket: agganciabili (recupero gratis) / chimici / non-agganciabili (comprare o buco)."""
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import re as _re
    _qualif = _re.compile(r"\b(dop|igp|docg|doc|pdo|pgi|igt|stg|tradizionale|riserva|extra|biologico|bio)\b|\d+\s*anni|\d{4}", _re.I)
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute(
                """SELECT id, lower(name) FROM nodes n
                   WHERE n.type IN ('Ingrediente','Prodotto')
                     AND EXISTS (SELECT 1 FROM edges e WHERE e.from_id=n.id AND e.relation='contiene_composto')""")
            padri = {}
            padri_id = set()
            for pid, pn in cur.fetchall():
                padri_id.add(pid)
                if pn and pn not in padri:
                    padri[pn] = pid
            cur.execute(
                """SELECT id, name FROM nodes n
                   WHERE n.type IN ('Ingrediente','Prodotto')
                     AND n.padre_ahn_id IS NULL
                     AND NOT EXISTS (SELECT 1 FROM edges e WHERE e.from_id=n.id AND e.relation='contiene_composto')""")
            orfani = cur.fetchall()
            cur.close()
        chimici = 0
        proposte = []
        non_match = []
        for oid, onome in orfani:
            nl = (onome or "").strip().lower()
            # euristica chimici mis-tipati: underscore, 'acido ...', suffisso oil
            if (not nl) or ("_" in nl) or nl.startswith("acido ") or nl == "acetaldeide" or nl.endswith(" oil"):
                chimici += 1
                continue
            base = _re.sub(r"\s+", " ", _qualif.sub(" ", nl)).strip()
            parent = None
            metodo = None
            for it_word, ahn in _ALIAS.items():
                if _parola_intera(it_word, base):
                    cand = "ahn_" + ahn
                    if cand in padri_id:
                        parent = cand
                        metodo = f"alias:{it_word}->{ahn}"
                        break
            if not parent:
                for w in base.split():
                    if len(w) >= 4 and w in padri:
                        parent = padri[w]
                        metodo = f"parola:{w}"
                        break
            if parent:
                proposte.append({"orfano": onome, "padre": parent, "metodo": metodo})
            else:
                non_match.append(onome)
        return jsonify({
            "totale_orfani": len(orfani),
            "chimici_mis_tipati": chimici,
            "agganciabili": len(proposte),
            "non_agganciabili": len(non_match),
            "proposte_campione": proposte[:60],
            "non_agganciabili_campione": non_match[:60],
            "nota": "DRY-RUN: nessuna scrittura. Rivedi le proposte prima di applicare i link.",
        })
    except Exception as e:
        return _errore(e)


@bp.route("/v1/criteri/eredita-gusto", methods=["GET", "POST"])
def criteri_eredita_gusto():
    """EREDITA' VARIETA'->GENERICO (copertura gusti). Per ogni Ingrediente/Prodotto senza
    un asse-gusto, se ha un padre (padre_ahn_id gia' impostato OPPURE alias a confine di
    parola ad alta confidenza) eredita dal padre SOLO gli assi che gli mancano E SOLO se
    sul padre quell'asse ha una fonte SOLIDA (misurato/verificato/derivato/banco: lo
    'stimato' NON si eredita, altrimenti il figlio sembrerebbe piu' certo del padre).
    Scrive stato 'derivato-da-generico', fonte 'da «padre» (stato_padre)'. DRY-RUN di
    default: NON scrive. Scrive solo con ?conferma=applica e l'auth admin (header X-Admin-Secret o sessione).
    Principio Matter: un valore ereditato falso e' peggio di un nodo vuoto.
    Param: ?blocco=N&dim=M (fette, no timeout) · ?stati=a,b (override stati fidati) ·
    ?limite=N (quante proposte nel campione, default 1000)."""
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json, re as _re
    applica = (request.args.get("conferma") or "") == "applica"
    if applica and not _admin_ok():
        return jsonify({"errore": "scrittura: non autorizzato"}), 403
    try:
        blocco = int(request.args.get("blocco") or 0)
        dim = int(request.args.get("dim") or 0)
        limite = int(request.args.get("limite") or 1000)
    except ValueError:
        blocco, dim, limite = 0, 0, 1000
    stati_param = (request.args.get("stati") or "").strip().lower()
    STATI_FIDATI = set(s.strip() for s in stati_param.split(",") if s.strip()) \
        if stati_param else {"misurato", "verificato", "derivato", "banco"}
    _qualif = _re.compile(r"\b(dop|igp|docg|doc|pdo|pgi|igt|stg|tradizionale|riserva|extra|biologico|bio)\b|\d+\s*anni|\d{4}", _re.I)
    ASSI = ("dolce", "salato", "grasso", "acido", "umami", "amaro")
    try:
        with connessione() as conn:
            cur = conn.cursor()
            # PADRI: nodi con un asse-gusto SOLIDO in proprieta_meta (grezzo + fonte) =
            # la stessa regola con cui il cruscotto conta "misurato". Il figlio eredita
            # solo cio' che e' davvero sorgentato e, scritto nello STESSO campo, viene
            # a sua volta contato e mostrato in scheda (Quaderno A).
            cur.execute("""SELECT id, name, data FROM nodes
                           WHERE type IN ('Ingrediente','Prodotto') AND (data ? 'proprieta_meta')""")
            padri = {}          # id -> (nome, {asse: (val, grezzo, fonte)})
            for pid, pname, pdata in cur.fetchall():
                dd = pdata if isinstance(pdata, dict) else (_json.loads(pdata) if pdata else {})
                prop = dd.get("proprieta") or {}
                meta = dd.get("proprieta_meta") or {}
                solidi = {}
                for a in ASSI:
                    m = meta.get(a) or {}
                    if m.get("grezzo") is not None and m.get("fonte") and prop.get(a) is not None:
                        solidi[a] = (prop[a], m.get("grezzo"), m.get("fonte"))
                if solidi:
                    padri[pid] = (pname, solidi)
            # FIGLI: tutti gli Ingrediente/Prodotto (ordine stabile per i blocchi)
            cur.execute("""SELECT id, name, data, padre_ahn_id FROM nodes
                           WHERE type IN ('Ingrediente','Prodotto') ORDER BY id""")
            figli = cur.fetchall()
            if dim and dim > 0:
                figli = figli[blocco * dim:(blocco + 1) * dim]
            proposte = []
            scritti = 0
            gia_completi = 0
            senza_padre = 0
            stop_saltati = 0
            # preparazioni: NON ereditano il profilo della materia cruda (uno sciroppo di
            # nocciola non ha il grasso della nocciola). Si sorgenteranno a parte.
            _PREP = ("sciroppo", "pralinato", "gelato", "variegato", "liquore", "confettura",
                     "marmellata", "pasta di", "crema di", "olio di", "estratto",
                     "farina di", "latte di", "succo di", "burro di", "purea")
            prep_saltati = 0
            for fid, fname, fdata, padre_col in figli:
                dd = fdata if isinstance(fdata, dict) else (_json.loads(fdata) if fdata else {})
                prop = dd.get("proprieta") or {}
                meta = dd.get("proprieta_meta") or {}
                # "manca" = asse non ancora SOLIDO sul figlio (no grezzo+fonte in meta)
                mancanti = []
                for a in ASSI:
                    m = meta.get(a) or {}
                    if not (m.get("grezzo") is not None and m.get("fonte")):
                        mancanti.append(a)
                if not mancanti:
                    gia_completi += 1
                    continue
                nl = (fname or "").strip().lower()
                # 1) padre esplicito gia' nel grafo (curato, vale anche per le preparazioni)
                padre_id = padre_col if (padre_col and padre_col in padri) else None
                metodo = "padre_ahn_id" if padre_id else None
                # 2) altrimenti alias a confine di parola (salta preparazioni e stop-list)
                if not padre_id:
                    base = _re.sub(r"\s+", " ", _qualif.sub(" ", nl)).strip()
                    if base in _EREDITA_STOP:
                        stop_saltati += 1
                        continue
                    if any(p in nl for p in _PREP):
                        prep_saltati += 1
                        continue
                    for it_word, ahn in _ALIAS.items():
                        if _parola_intera(it_word, base):
                            cand = "ahn_" + ahn
                            if cand in padri:
                                padre_id = cand
                                metodo = f"alias:{it_word}"
                                break
                if not padre_id:
                    senza_padre += 1
                    continue
                pname, solidi = padri[padre_id]
                eredita = {a: solidi[a] for a in mancanti if a in solidi}  # a -> (val,grezzo,fonte)
                if not eredita:
                    senza_padre += 1
                    continue
                proposte.append({"figlio": fname, "figlio_id": fid, "padre": pname,
                                 "padre_id": padre_id, "metodo": metodo,
                                 "eredita": {a: v[0] for a, v in eredita.items()}})
                if applica:
                    for a, (val, grezzo, fonte) in eredita.items():
                        prop[a] = val
                        meta[a] = {"stato": "derivato-da-generico",
                                   "fonte": f"da «{pname}» — {fonte}",
                                   "grezzo": grezzo, "base": padre_id}
                    dd["proprieta"] = prop
                    dd["proprieta_meta"] = meta
                    cur.execute("UPDATE nodes SET data=%s WHERE id=%s",
                                (_json.dumps(dd, ensure_ascii=False), fid))
                    scritti += 1
            if applica:
                conn.commit()
            cur.close()
        return jsonify({
            "modo": "APPLICATO" if applica else "DRY-RUN",
            "assi": list(ASSI),
            "padri_disponibili": len(padri),
            "figli_esaminati": len(figli),
            "blocco": blocco, "dim": dim,
            "proposte_totali": len(proposte),
            "scritti": scritti,
            "gia_completi": gia_completi,
            "senza_padre_utile": senza_padre,
            "preparazioni_saltate": prep_saltati,
            "stop_list_saltati": stop_saltati,
            "proposte_campione": proposte[:max(0, limite)],
            "nota": (("APPLICATO: scritte " + str(scritti) + " eredita' su proprieta_meta.")
                     if applica else
                     "DRY-RUN: nessuna scrittura. Applica con ?conferma=applica e l'auth admin (header X-Admin-Secret o sessione da /admin/accesso)")
                    + " Eredita su proprieta_meta (grezzo+fonte) solo assi gia' solidi sul "
                      "padre; varieta' incluse, preparazioni escluse.",
        })
    except Exception as e:
        return _errore(e)


# --- LINK VERTICALI protocollo->fenomeno (moat): matcher STRETTO ---------------
# Il vecchio matcher prendeva OGNI parola >=5 lettere del nome-fenomeno come radice
# e agganciava su un solo stem: cosi' "La pasta e l'acqua di cottura" catturava
# qualunque "cottura X" (sundae, tiradito, steak...). Meta' falsi.
# Qui invece: una lista CURATA di termini DISTINTIVI. Un termine (o una coppia) deve
# comparire sia nel TESTO del protocollo sia nel NOME del fenomeno, e deve risolvere
# a UN SOLO fenomeno. Le parole generiche (cottura, conservazione, equilibrio,
# montatura, latte, zucchero, affinamento) sono fuori di proposito.
# Principio Matter: un arco falso e' peggio di un testo non collegato. Precisione > copertura.
# (termini_distintivi, id_fenomeno_esplicito_o_None).
# id esplicito = confermato dai dati reali (vince sull'ambiguita' di nome: "emulsion"
# compare sia in "Emulsione" sia in "Ganache (emulsione...)"). id None = risolto per
# nome solo se UNICO (altrimenti la regola non nasce, nessun falso).
_TERMINI_FEN_DISTINTIVI = [
    (("gelatinizz",),     "fen-gelatinizzazione"),
    (("emulsion",),       "fen-emulsione"),
    (("amaro", "bitter"), "fen-amaro-bitter"),
    (("farina", "forza"), "fen-farina-forza"),
    (("shakera",),        "fen-shakerare-mescolare"),
    (("maillard",),       None),   # risolto per nome se esiste ed e' unico
    (("caramellizz",),    None),
]


def _regole_fenomeni(fen):
    """fen: lista (fid, fname). Ritorna [(termini, fid)]. Con id esplicito: usato se il
    nodo esiste. Senza id: risolto per nome solo se UNICO. Ambiguo/assente -> regola non nasce."""
    fen_ids = {fid for fid, _ in fen}
    regole = []
    for termini, esplicito in _TERMINI_FEN_DISTINTIVI:
        if esplicito:
            if esplicito in fen_ids:
                regole.append((termini, esplicito))
        else:
            cand = [fid for fid, fname in fen if all(t in (fname or "").lower() for t in termini)]
            if len(cand) == 1:
                regole.append((termini, cand[0]))
    return regole


def _match_testo_fenomeno(testo, regole):
    """Prima regola i cui termini sono TUTTI nel testo. Altrimenti None."""
    tl = (testo or "").lower()
    for termini, fid in regole:
        if all(t in tl for t in termini):
            return fid
    return None


@bp.route("/v1/criteri/link-fenomeni", methods=["GET"])
def criteri_link_fenomeni():
    """DRY-RUN (moat, collegamenti verticali): legge il testo-fenomeni di ogni Protocollo e propone
    l'arco al nodo Fenomeno giusto, con MATCH STRETTO (termini distintivi, no parole generiche).
    NON scrive. Mostra proposte (complete), gia'-linkati, e i testi non-matchati distinti (coda lunga:
    spesso tecniche o passi di cottura generici, non fenomeni). Param opzionale ?ingrediente=pomodoro."""
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    from flask import request
    filtro_ing = (request.args.get("ingrediente") or "").strip().lower()
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, name FROM nodes WHERE type='Fenomeno'")
            fen = [(r[0], r[1]) for r in cur.fetchall()]
            regole = _regole_fenomeni(fen)
            nomi_fen = {fid: fname for fid, fname in fen}
            if filtro_ing:
                cur.execute("""SELECT DISTINCT n.id, n.name, n.data FROM edges e JOIN nodes n ON n.id=e.from_id
                               JOIN nodes i ON i.id=e.to_id
                               WHERE e.relation='usa_reagente' AND n.type='Protocollo'
                                 AND LOWER(i.name) LIKE %s AND n.data ? 'fenomeni'""", (f"%{filtro_ing}%",))
            else:
                cur.execute("SELECT id, name, data FROM nodes WHERE type='Protocollo' AND data ? 'fenomeni'")
            prot = cur.fetchall()
            cur.close()
        gia_linkati = 0
        testo_totale = 0
        proposte = []
        non_match_conta = {}
        for pid, pname, data in prot:
            dd = data if isinstance(data, dict) else (_json.loads(data) if data else {})
            for f in (dd.get("fenomeni") or []):
                if isinstance(f, dict):
                    if f.get("slug") or f.get("fenomeno_id"):
                        gia_linkati += 1
                        continue
                    txt = str(f.get("nome", ""))
                else:
                    txt = str(f)
                if not txt.strip():
                    continue
                testo_totale += 1
                fid = _match_testo_fenomeno(txt, regole)
                if fid:
                    proposte.append({"protocollo": pname, "testo": txt, "fenomeno": fid, "nome_fen": nomi_fen.get(fid)})
                else:
                    non_match_conta[txt] = non_match_conta.get(txt, 0) + 1
        # proposte per fenomeno (riepilogo che Michele puo' leggere a colpo d'occhio)
        per_fen = {}
        for p in proposte:
            per_fen[p["nome_fen"]] = per_fen.get(p["nome_fen"], 0) + 1
        non_match_distinti = sorted(non_match_conta.items(), key=lambda kv: -kv[1])
        return jsonify({
            "filtro_ingrediente": filtro_ing or "(tutti)",
            "protocolli_con_fenomeni": len(prot),
            "voci_fenomeno_testo": testo_totale,
            "gia_linkati": gia_linkati,
            "regole_attive": [{"termini": list(t), "fenomeno": fid, "nome_fen": nomi_fen.get(fid)} for t, fid in regole],
            "proposte_arco": len(proposte),
            "proposte_per_fenomeno": per_fen,
            "proposte": proposte,
            "non_matchati_distinti": len(non_match_distinti),
            "non_matchati": [{"testo": t, "conta": c} for t, c in non_match_distinti],
            "nota": "DRY-RUN: nessuna scrittura. Match stretto per termini distintivi. "
                    "I non-matchati sono quasi tutti passi di cottura generici o tecniche, non fenomeni.",
        })
    except Exception as e:
        return _errore(e)


def _admin_ok():
    """Auth scritture: controllo admin centrale (admin_auth.admin_ok: header X-Admin-Secret o
    sessione admin con CSRF; mai ?s=). Nessun endpoint di scrittura senza questo."""
    import admin_auth
    return admin_auth.admin_ok(request)


@bp.route("/v1/criteri/link-fenomeni/applica", methods=["GET", "POST"])
def criteri_link_fenomeni_applica():
    """APPLICA i link verticali protocollo->fenomeno con le STESSE regole strette del dry-run.
    Scrive slug+fenomeno_id nelle voci-fenomeno sciolte che matchano una regola distintiva.
    Idempotente (salta le gia'-linkate). Protetto: secret admin + ?conferma=applica (intento)."""
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    if not _admin_ok():
        return jsonify({"errore": "non autorizzato"}), 403
    if (request.args.get("conferma") or "") != "applica":
        return jsonify({"nota": "Sicurezza: aggiungi ?conferma=applica per scrivere gli archi."}), 400
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("SELECT id, name FROM nodes WHERE type='Fenomeno'")
            fen = [(r[0], r[1]) for r in cur.fetchall()]
            regole = _regole_fenomeni(fen)
            cur.execute("SELECT id, name, data FROM nodes WHERE type='Protocollo' AND data ? 'fenomeni'")
            prot = cur.fetchall()
            scritti = 0
            protocolli_toccati = 0
            dettaglio = []
            for pid, pname, data in prot:
                dd = data if isinstance(data, dict) else (_json.loads(data) if data else {})
                cambiato = False
                for f in (dd.get("fenomeni") or []):
                    if not isinstance(f, dict):
                        continue
                    if f.get("slug") or f.get("fenomeno_id"):
                        continue
                    fid = _match_testo_fenomeno(str(f.get("nome", "")), regole)
                    if fid:
                        f["slug"] = fid
                        f["fenomeno_id"] = fid
                        cambiato = True
                        scritti += 1
                        dettaglio.append({"protocollo": pname, "testo": f.get("nome"), "fenomeno": fid})
                if cambiato:
                    cur.execute("UPDATE nodes SET data=%s WHERE id=%s",
                                (_json.dumps(dd, ensure_ascii=False), pid))
                    protocolli_toccati += 1
            conn.commit()
            cur.close()
        return jsonify({
            "scritti": scritti,
            "protocolli_toccati": protocolli_toccati,
            "dettaglio": dettaglio,
            "nota": "Archi slug materializzati. Rilanciare e' sicuro: idempotente.",
        })
    except Exception as e:
        return _errore(e)


# --- PULIZIA INGREDIENTI (punto 2): classificatore DRY-RUN -----------------------
# Separa i 1740 orfani in tre classi deterministiche, SENZA scrivere:
#   chimici     = nodi mis-tipati (non sono ingredienti: '_', 'acido ...', ' oil', acetaldeide)
#   usda_grezzi = doppioni USDA in inglese tecnico (marker USDA o >=2 virgole) di nodi che
#                 spesso esistono gia' in forma IT/Ahn -> spazzatura da togliere
#   non_mappati = ingredienti VERI senza profilo chimico (ostriche, seppia, oolong, inulina...)
#                 -> la sezione "non mappati" onesta, da dichiarare, non da gonfiare
_MARK_USDA = ["beverage", "distilled", "alcoholic", "raw", "cooked", "prepared", "unprepared",
              "with salt", "without salt", "proof", "nfs", "ns as to", "includes", "commercially",
              "broilers", "drained", "unenriched", "flesh and skin"]


def _classe_orfano(nome):
    nl = (nome or "").strip().lower()
    if (not nl) or ("_" in nl) or nl.startswith("acido ") or nl == "acetaldeide" or nl.endswith(" oil"):
        return "chimico"
    if any(m in nl for m in _MARK_USDA) or (nome or "").count(",") >= 2:
        return "usda_grezzo"
    return "non_mappato"


@bp.route("/v1/criteri/pulizia-ingredienti", methods=["GET"])
def criteri_pulizia_ingredienti():
    """DRY-RUN: classifica gli orfani (nodi Ingrediente/Prodotto senza composti ne' padre) in
    chimici mis-tipati / doppioni USDA grezzi / non-mappati veri. NON scrive. Dai numeri reali
    si decide cosa togliere (doppioni) e cosa dichiarare (non-mappati veri)."""
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute(
                """SELECT id, name FROM nodes n
                   WHERE n.type IN ('Ingrediente','Prodotto')
                     AND n.padre_ahn_id IS NULL
                     AND NOT EXISTS (SELECT 1 FROM edges e WHERE e.from_id=n.id AND e.relation='contiene_composto')""")
            orfani = cur.fetchall()
            cur.close()
        classi = {"chimico": [], "usda_grezzo": [], "non_mappato": []}
        for oid, onome in orfani:
            classi[_classe_orfano(onome)].append({"id": oid, "nome": onome})
        return jsonify({
            "totale_orfani": len(orfani),
            "conteggio": {k: len(v) for k, v in classi.items()},
            "chimici_campione": [x["nome"] for x in classi["chimico"][:40]],
            "usda_grezzi_campione": [x["nome"] for x in classi["usda_grezzo"][:40]],
            "non_mappati_campione": [x["nome"] for x in classi["non_mappato"][:60]],
            "nota": "DRY-RUN: nessuna scrittura. chimico=da ri-tipizzare; usda_grezzo=doppioni da "
                    "togliere; non_mappato=ingredienti veri da dichiarare come sezione onesta.",
        })
    except Exception as e:
        return _errore(e)


# --- CABLAGGIO USDA -> ASSI DEL GUSTO (Fase 2, dati reali) -----------------------
# Rifa' giusto cio' che il vecchio 'flask import-usda' faceva male (creava nodi usda_ a parte
# con acqua/proteine). Qui: prende zuccheri/sodio/grassi da USDA (pubblico dominio) per fdc_id
# verificato, DERIVA dolce/salato/grasso 0-10 e li scrive come `proprieta` SUL NODO CANONICO
# (pomodoro, non usda_tomato), taggati `derivato` con la fonte. Endpoint (no CLI), protetto, dry-run.
# Gli ancoraggi 0-10 sono PROVVISORI (vedi SCALE-SENSORIALI): si tarano al banco.
_USDA_CORE = {
    # italiano (per _risolvi_nodo) -> fdc_id USDA verificato
    "pomodoro": 170457, "limone": 167747, "lime": 168195, "mela": 171688,
    "fragola": 167762, "parmigiano": 173420, "burro": 789828, "latte": 171265,
    "zucchero": 169655, "miele": 169640, "olio di oliva": 171413, "aglio": 169230,
    "cipolla": 170000, "carota": 170393, "patata": 170026, "spinaci": 168462,
}
# --- +56 mappature USDA verificate (ondata 2026-11-01): fdc_id letti dalle schede
#     FoodData Central (Foundation/SR Legacy, mai Branded), valori chiave confermati.
#     Forme scelte (note): basilico/prezzemolo/rosmarino FRESCHI; aceto=vino rosso;
#     cioccolato=fondente 70-85%; peperone=verde; caffè=espresso; prosciutto cotto
#     (il crudo stagionato NON esiste come scheda generica → lasciato fuori); legumi
#     = semi crudi secchi. Escluso "panna montata" (spray zuccherato, doppione di panna).
_USDA_CORE.update({
    "farina di grano": 168894, "uovo": 748967, "panna": 170859, "yogurt": 2259793,
    "mozzarella": 170845, "ricotta": 170851, "pane": 2758993, "riso": 169756,
    "pasta secca": 169736, "basilico": 172232, "prezzemolo": 170416, "rosmarino": 173473,
    "pepe nero": 170931, "sale": 173468, "aceto": 172240, "senape": 326698,
    "cacao": 169593, "cioccolato fondente": 170273, "mandorle": 170567, "nocciole": 170581,
    "noci": 170187, "pinoli": 170591, "banana": 173944, "arancia": 746771,
    "pesca": 325430, "pera": 169118, "ciliegia": 171719, "uva": 174683,
    "ananas": 2346398, "pomodoro secco": 168567, "peperone": 170427, "zucchina": 169291,
    "melanzana": 169228, "funghi champignon": 169251, "prosciutto cotto": 168295,
    "pancetta": 168277, "pollo": 171077, "manzo": 171796, "maiale": 168314,
    "salmone": 175167, "tonno": 175159, "gambero": 175179, "cozze": 174216,
    "fagioli": 175193, "ceci": 173756, "lenticchie": 172420, "piselli": 170419,
    "mais": 169998, "broccolo": 747447, "cavolfiore": 169986, "zucca": 168448,
    "lattuga": 169247, "rucola": 169387, "sedano": 169988, "finocchio": 2747655,
    "caffè": 171891,
})
# --- +58 mappature USDA (ondata 2, 2026-11-01): fdc_id dai dataset ufficiali USDA
#     (SR Legacy 2018 + Foundation 2025), valori chiave confermati. Focus bar/forno/
#     pasticceria. Proxy segnalati: sciroppo di glucosio=corn syrup, gorgonzola=blue,
#     provola=provolone, cavolo nero=kale, scarola=endive. Esclusi i Branded e i doppioni.
_USDA_CORE.update({
    "lievito di birra": 175043, "bicarbonato": 175040, "zucchero di canna": 168833,
    "sciroppo di glucosio": 168837, "burro di cacao": 171421, "vaniglia": 173471,
    "noce moscata": 171326, "semi di sesamo": 170150, "semi di girasole": 170562,
    "semi di zucca": 170556, "uvetta": 168165, "fichi secchi": 174665,
    "albicocche secche": 173941, "datteri": 168191, "cocco": 170169,
    "farina di mandorle": 170568, "farina integrale": 168893, "farina di mais": 170290,
    "avena": 173904, "succo d'arancia": 169098, "succo di pompelmo": 173039,
    "succo di mirtillo rosso": 168117, "scorza d'agrume": 169103, "menta": 173474,
    "salsa piccante": 174527, "olive": 169094, "gorgonzola": 172175, "pecorino": 171249,
    "fontina": 170843, "gruviera": 171242, "feta": 173420, "provola": 170850,
    "caprino": 173435, "salame": 174603, "mortadella": 174573, "sgombro": 175119,
    "baccalà": 174190, "polpo": 174218, "calamaro": 174223, "seppia": 174215,
    "vongole": 174214, "capesante": 174220, "cavolo": 169975, "cavolo nero": 168421,
    "verza": 170388, "bietola": 169991, "radicchio": 168564, "cicoria": 169992,
    "scarola": 168412, "topinambur": 169236, "carciofo": 169205, "asparago": 168389,
    "porro": 169246, "scalogno": 170499, "timo": 173470, "origano": 171328,
    "salvia": 170935, "alloro": 170917,
})
# agganci FISSI dove _risolvi_nodo sbaglia (verificati col dry-run): nodo canonico corretto
_USDA_NODO_FISSO = {
    "lime": "ing-lime",            # non kaffir
    "zucchero": "prod_zucchero",   # zucchero, non lo sciroppo
    "olio di oliva": "ing-olio-evo",  # l'EVO vero, non il nodo fis_
}
# ancoraggi (valore_grezzo_per_100g -> voto 0..10), PROVVISORI
_ANCORE_DOLCE = [(0, 0), (5, 2), (10, 4), (15, 6), (50, 8), (100, 10)]          # zuccheri g
_ANCORE_SALATO = [(0, 0), (50, 1), (400, 3), (800, 5), (2500, 8), (38000, 10)]  # sodio mg
_ANCORE_GRASSO = [(0, 0), (3, 2), (15, 5), (50, 7), (81, 8), (100, 10)]         # grassi g


def _scala(v, punti):
    """Interpolazione lineare a tratti tra gli ancoraggi, con clamp 0..10."""
    if v is None:
        return None
    if v <= punti[0][0]:
        return 0.0
    for (x0, y0), (x1, y1) in zip(punti, punti[1:]):
        if v <= x1:
            if x1 == x0:
                return round(y1, 1)
            return round(y0 + (y1 - y0) * (v - x0) / (x1 - x0), 1)
    return 10.0


def _usda_nutrienti(fdc_id, key):
    """Prende zuccheri/sodio/grassi (per 100g) da USDA FoodData Central per fdc_id."""
    import urllib.request as _u, json as _j
    url = f"https://api.nal.usda.gov/fdc/v1/food/{fdc_id}?api_key={key}"
    req = _u.Request(url, headers={"User-Agent": "Matter/1.0"})
    with _u.urlopen(req, timeout=30) as r:
        d = _j.loads(r.read().decode())
    zuccheri = sodio = grassi = None
    nome = d.get("description", "")
    for n in d.get("foodNutrients", []):
        nm = (n.get("nutrient", {}) or {}).get("name", "") or ""
        amt = n.get("amount")
        if amt is None:
            continue
        low = nm.lower()
        if "sugars" in low and "added" not in low and zuccheri is None:
            zuccheri = float(amt)
        elif low.startswith("sodium") and sodio is None:
            sodio = float(amt)
        elif "total lipid" in low and grassi is None:
            grassi = float(amt)
    return {"nome_usda": nome, "zuccheri_g": zuccheri, "sodio_mg": sodio, "grassi_g": grassi}


# --- ACIDO (pH) + UMAMI (glutammato) da dati pubblici, sul core -------------------
_PH_CORE = {
    "pomodoro": 4.3, "limone": 2.3, "lime": 2.3, "mela": 3.4, "fragola": 3.4,
    "parmigiano": 5.4, "latte": 6.7, "miele": 3.9, "aglio": 5.8, "cipolla": 5.5,
    "carota": 6.0, "patata": 5.7, "spinaci": 5.6,
}
# --- pH verificati (ondata 2026-11-01): FDA/CFSAN "Approximate pH of Foods" 2007,
#     + burro da Clemson Coop. Extension. Valore = centro del range della fonte.
#     Esclusi per onesta': vino/birra/caffe'/cola (non in tabella FDA), mango/melanzana
#     (fonti in conflitto), te' (FDA 7.2 anomalo). "meglio vuoto che sbagliato".
_PH_CORE.update({
    "arancia": 4.02, "succo d'arancia": 3.73, "pompelmo": 3.38, "mandarino": 3.90,
    "succo di mirtillo rosso": 2.41, "pesca": 3.68, "albicocca": 4.05, "ciliegia": 4.28,
    "uva": 3.31, "ananas": 3.60, "lampone": 3.59, "mirtillo": 3.23, "melograno": 3.07,
    "fico": 5.52, "prugna": 3.95, "melone": 6.34, "anguria": 5.39, "nettarina": 4.05,
    "cachi": 4.56, "banana": 4.85, "more": 4.18, "uva spina": 2.95, "tamarindo": 3.00,
    "rabarbaro": 3.25, "datteri": 4.51, "lychee": 4.86, "aceto": 2.90, "aceto di mele": 3.10,
    "panna": 6.59, "burro": 6.25, "latticello": 4.62, "cheddar": 5.90, "crauti": 3.45,
    "pane bianco": 5.60, "peperone": 5.05, "zucchina": 5.90, "cetriolo": 5.45, "cavolo": 6.00,
    "broccolo": 6.58, "sedano": 5.85, "funghi": 6.35, "mais": 6.20, "piselli": 6.55,
    "fagioli": 6.05, "cavolfiore": 6.63, "asparago": 6.35, "barbabietola": 5.95, "zucca": 5.20,
    "lattuga": 5.98, "rapa": 5.60, "porro": 5.84, "patata dolce": 5.45, "prezzemolo": 5.85,
    "olive nere": 6.50, "olive verdi": 4.10, "capperi": 6.00, "senape": 4.78, "ketchup": 3.91,
    "salsa di soia": 4.90, "salsa worcestershire": 3.82, "melassa": 5.15, "sciroppo d'acero": 5.15,
    "marmellata di agrumi": 3.17, "confettura di frutta": 4.00, "burro di arachidi": 6.28,
})
# --- pH bevande verificati (ondata 2026-11-01): fonti food-science dedicate, NON la
#     tabella FDA (che non contiene bevande). Espresso e limonata esclusi (nessuna fonte
#     misurata solida). te' nero/verde quasi neutri in acqua di rubinetto (Barac 2023):
#     contribuiscono poco all'asse acido, ma il valore e' misurato e citabile.
_PH_CORE.update({
    "vino bianco": 3.2, "vino rosso": 3.6, "spumante": 3.0, "birra chiara": 4.2,
    "birra scura": 4.3, "caffè": 5.0, "tè nero": 6.6, "tè verde": 6.6, "cola": 2.5,
    "succo di mela": 3.7, "succo di pompelmo": 3.1, "sidro": 3.5, "kombucha": 3.2,
    "acqua tonica": 2.5, "latte di mandorla": 8.2, "latte di soia": 7.5,
    "soda al limone": 2.7, "energy drink": 3.4, "sherry": 3.37,
})
# --- agrumi da bar (ondata 2026-11-11): pH da letteratura dedicata (CIQUAL/FDA non li hanno).
#     Solo valori con fonte solida. Esclusi per onesta' (nessun pH citabile pulito):
#     yuzu, cedro, chinotto, calamansi — i paper danno gli acidi organici ma non il pH. ---
_PH_CORE.update({
    "bergamotto": 2.5,  # succo, Giuffre 2019 Antioxidants + 2020 Emir.J.Food Agric. (pH 2.43-2.58 / 2.2-2.8)
})
# --- +12 pH (ondata 2, 2026-11-01): FDA/CFSAN "Approximate pH of Foods" 2007 ---
_PH_CORE.update({
    "olive": 6.75, "salsa piccante": 3.24, "gruviera": 6.15, "gorgonzola": 5.54,
    "albicocche secche": 4.05, "uvetta": 3.95, "fichi secchi": 5.52, "carciofo": 5.75,
    "topinambur": 5.97, "verza": 6.30, "cicoria": 5.98, "scalogno": 5.50,
})
# Fonte per-ingrediente per l'asse acido. Dove assente, il runner usa il default
# "pH FDA/extension" (vero per frutta/verdura/condimenti della tabella FDA/Clemson).
# Le bevande NON vengono da FDA: ognuna porta qui la sua citazione reale.
_PH_FONTE = {
    "vino bianco": "pH — NMSU Wine Analysis + Barac 2023",
    "vino rosso": "pH — NMSU Wine Analysis + Barac 2023",
    "spumante": "pH — Sommer 2024, Fermentation 10:212 (stile Champagne)",
    "birra chiara": "pH — Sensorex + Barac 2023",
    "birra scura": "pH — Sensorex (stout/porter)",
    "caffè": "pH — Eddin 2023 (drip) + SCA (4.5-6.0)",
    "tè nero": "pH — Barac 2023 (acqua di rubinetto; diverge in acqua distillata)",
    "tè verde": "pH — Barac 2023 (acqua di rubinetto)",
    "cola": "pH — Barac 2023 + Suh 2013",
    "succo di mela": "pH — FDA Approximate pH of Foods",
    "succo di pompelmo": "pH — FDA Approximate pH of Foods",
    "sidro": "pH — Murphy & Son",
    "kombucha": "pH — Lind 2023, Acta Odontol Scand 81(6)",
    "acqua tonica": "pH — Barac 2023 (Schweppes Bitter Lemon, famiglia tonica)",
    "latte di mandorla": "pH — Milovanovic 2023, SBT (singolo studio)",
    "latte di soia": "pH — FDA vs Milovanovic 2023 (fonti divergenti)",
    "soda al limone": "pH — Barac 2023 (Sprite) + Suh 2013",
    "energy drink": "pH — Barac 2023 + Reddy 2016",
    "sherry": "pH — FDA Approximate pH of Foods",
}
_GLU_CORE = {
    "pomodoro": 240, "parmigiano": 1200, "latte": 2, "aglio": 100, "cipolla": 50,
    "carota": 40, "spinaci": 50, "patata": 100, "mela": 5, "fragola": 5,
    "miele": 0, "zucchero": 0, "burro": 5, "olio di oliva": 0, "limone": 3, "lime": 3,
}
_ANCORE_ACIDO = [(0, 0), (1.5, 3), (2.5, 5), (3.5, 7), (4.7, 9), (5.2, 10)]
_ANCORE_UMAMI = [(0, 0), (50, 1.5), (150, 3), (400, 5), (800, 7), (1200, 8.5), (1600, 10)]

# --- LOTTO umami sorgentato 2026-11-12. Fonte: Umami Information Center
# (umamiinfo.com/richfood/foodstuff). Glutammato libero mg/100g. Range -> estremo
# inferiore (non sovrastima). Stagionatura formaggi nel commento. Nessun valore inventato.
_GLU_CORE.update({
    # pesce e frutti di mare (seafood.html)
    "vongole": 210, "capesante": 140, "cozze": 110, "ricci di mare": 100,
    "ostriche": 40, "katsuobushi": 30, "calamari": 20, "polpo": 20,
    "sgombro": 10, "sardine": 10, "merluzzo": 5, "nori": 170,
    # verdure (vegetables.html)
    "radice di loto": 100, "broccoli": 30, "asparagi": 30, "cavolo": 30,
    "daikon": 30, "pomodoro secco": 650,
    # formaggi (cheese.html): comté 8 mesi, manchego 9 mesi, mozzarella fresca
    "comte": 539, "roquefort": 471, "emmental": 307, "manchego": 295,
    "brie": 292, "mozzarella": 0,
    # fermentati / salse (fermented.html)
    "salsa di pesce": 950, "salsa di ostriche": 900, "salsa di soia": 400,
    "natto": 140,
})
# Gia' in _GLU_CORE da un'ondata precedente con valori diversi -> lasciati a Michele,
# NON sovrascritti qui (UIC: acciughe 630 vs 300, cheddar 173 vs 180, mais 70 vs 90,
# sedano 20 vs 25; uguali: pollo 20, piselli 110, patata dolce 60, zenzero 20, miso 200).
# --- LOTTO acido sorgentato 2026-11-12. Fonte: FDA "Approximate pH of Foods".
# Buchi residui su nomi comuni (il resto era gia' coperto).
_PH_CORE.update({
    "succo di pomodoro": 4.10, "formaggio spalmabile": 4.10,
    "fiocchi di latte": 4.75, "prugna secca": 3.60, "cocco": 5.50,
})


@bp.route("/v1/criteri/gusti-ph-umami", methods=["GET", "POST"])
def criteri_gusti_ph_umami():
    """Caba ACIDO (da pH) e UMAMI (da glutammato) sui nodi del core. DRY-RUN; scrive con ?conferma=applica."""
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    applica = (request.args.get("conferma") or "") == "applica"
    # sovrascrivi_stima=1: il derivato SOSTITUISCE una stima debole (stimato/senza fonte).
    # Mai tocca misurato/verificato/banco/derivato. Serve perche' le stime occupano il posto
    # e la scrittura normale (solo-se-vuoto) le salterebbe.
    sovrascrivi = (request.args.get("sovrascrivi_stima") or "") == "1"
    _DEBOLI = (None, "stimato", "stima", "default")
    if applica and not _admin_ok():
        return jsonify({"errore": "scrittura: non autorizzato"}), 403
    def _puo_scrivere(prop, fonti, asse):
        if asse not in prop:
            return True
        if not sovrascrivi:
            return False
        return (fonti.get(asse) or {}).get("stato") in _DEBOLI
    righe = []
    scritti = 0
    aggiornati_da_stima = 0
    riempiti = 0          # asse vuoto -> derivato (nuova copertura)
    bloccati_stima = 0    # c'e' una stima ma sovrascrivi_stima=0 (non la tocco)
    bloccati_forte = 0    # c'e' gia' un valore forte (misurato/banco/derivato): non si tocca mai
    nomi = set(list(_PH_CORE.keys()) + list(_GLU_CORE.keys()))
    try:
        with connessione() as conn:
            cur = conn.cursor()
            for nome_it in sorted(nomi):
                voce = {"ingrediente": nome_it}
                fisso = _USDA_NODO_FISSO.get(nome_it)
                nodo = None
                if fisso:
                    cur.execute("SELECT id, name FROM nodes WHERE id=%s", (fisso,))
                    rr = cur.fetchone()
                    if rr:
                        nodo = (rr[0], rr[1])
                if not nodo:
                    nodo = _risolvi_nodo(cur, nome_it)
                if not nodo:
                    voce["stato"] = "nodo non trovato"
                    righe.append(voce)
                    continue
                voce["nodo"] = nodo[0]
                ph = _PH_CORE.get(nome_it)
                glu = _GLU_CORE.get(nome_it)
                acido = _scala(7 - ph, _ANCORE_ACIDO) if ph is not None else None
                umami = _scala(glu, _ANCORE_UMAMI) if glu is not None else None
                voce["grezzo"] = {"pH": ph, "glutammato_mg": glu}
                voce["derivato"] = {"acido": acido, "umami": umami}
                # stato attuale del nodo: letto SEMPRE (serve l'anteprima anche in DRY-RUN)
                cur.execute("SELECT data FROM nodes WHERE id=%s", (nodo[0],))
                row = cur.fetchone()
                dd = row[0] if (row and isinstance(row[0], dict)) else (_json.loads(row[0]) if (row and row[0]) else {})
                prop = dd.get("proprieta") or {}
                fonti = dd.get("proprieta_fonti") or {}

                def _classifica(asse, val):
                    if val is None:
                        return None
                    if asse not in prop:
                        return "riempie"
                    st = (fonti.get(asse) or {}).get("stato")
                    if st in _DEBOLI:
                        return "aggiorna_stima" if sovrascrivi else "bloccato_stima"
                    return "bloccato_forte"

                azioni = {}
                for asse, val in (("acido", acido), ("umami", umami)):
                    a = _classifica(asse, val)
                    if a:
                        azioni[asse] = a
                        if a == "riempie": riempiti += 1
                        elif a == "aggiorna_stima": aggiornati_da_stima += 1
                        elif a == "bloccato_stima": bloccati_stima += 1
                        elif a == "bloccato_forte": bloccati_forte += 1
                voce["azioni"] = azioni

                if applica:
                    scritto = False
                    if acido is not None and _puo_scrivere(prop, fonti, "acido"):
                        prop["acido"] = acido
                        fonti["acido"] = {"stato": "derivato", "fonte": _PH_FONTE.get(nome_it, "pH FDA/extension"), "base": f"pH {ph}"}
                        scritto = True
                    if umami is not None and _puo_scrivere(prop, fonti, "umami"):
                        prop["umami"] = umami
                        fonti["umami"] = {"stato": "derivato", "fonte": "glutammato letteratura", "base": f"glutammato {glu} mg/100g"}
                        scritto = True
                    if scritto:
                        dd["proprieta"] = prop
                        dd["proprieta_fonti"] = fonti
                        cur.execute("UPDATE nodes SET data=%s WHERE id=%s", (_json.dumps(dd, ensure_ascii=False), nodo[0]))
                        scritti += 1
                        voce["stato"] = "scritto"
                righe.append(voce)
            if applica:
                conn.commit()
            cur.close()
        return jsonify({"modo": "APPLICATO" if applica else "DRY-RUN", "scritti": scritti,
                        "anteprima": {"riempie_vuoti": riempiti,
                                      "aggiorna_stime": aggiornati_da_stima,
                                      "bloccati_stima_no_overwrite": bloccati_stima,
                                      "bloccati_valore_forte": bloccati_forte},
                        "sovrascrivi_stima": sovrascrivi, "righe": righe})
    except Exception as e:
        return _errore(e)

# --- ESTENSIONE CORE (bar + bakery): aggiorna le mappe gusto senza toccare l'esistente ---
_USDA_CORE.update({
    "farina": 168944, "uovo": 171287, "tuorlo": 172185, "albume": 172183,
    "cacao": 169593, "cioccolato fondente": 170272, "caffe": 171890,
    "aceto balsamico": 172241, "yogurt": 170886, "panna": 2346386,
    "manzo": 174036, "salmone": 175167, "funghi": 169251, "mandorle": 170567,
    "riso": 169756, "banana": 173944, "arancia": 169098, "ananas": 169949,
})
_PH_CORE.update({
    "farina": 6.0, "uovo": 7.6, "albume": 9.0, "tuorlo": 6.3, "cacao": 5.8,
    "cioccolato fondente": 5.5, "caffe": 5.0, "aceto balsamico": 3.0, "yogurt": 4.4,
    "panna": 6.6, "manzo": 5.6, "salmone": 6.2, "funghi": 6.2, "mandorle": 6.5,
    "riso": 6.5, "banana": 4.8, "arancia": 3.7, "ananas": 3.5,
})
_GLU_CORE.update({
    "farina": 30, "uovo": 20, "albume": 20, "tuorlo": 10, "cacao": 100,
    "cioccolato fondente": 50, "caffe": 20, "aceto balsamico": 0, "yogurt": 5,
    "panna": 5, "manzo": 10, "salmone": 20, "funghi": 70, "mandorle": 40,
    "riso": 5, "banana": 15, "arancia": 20, "ananas": 20,
})
# --- +42 mappature USDA (ondata gusti-da-fare, 2026-11-01): fdc_id per gli ingredienti
# USATI nei protocolli ma senza gusto (da /v1/criteri/gusto-da-fare). Riempie dolce/salato/
# grasso al prossimo run USDA. fdc_id verificati su USDA FoodData Central (API + mirror);
# il DRY-RUN del runner resta il controllo finale sui valori derivati. Saltati di proposito:
# distillati, luppoli, malti, bitter di marca (nessun generico USDA pulito -> meglio vuoto).
_USDA_CORE.update({
    "Lievito di birra": 175043,          # Leavening agents, yeast, baker's, active dry
    "lievito di birra fresco": 175042,   # Leavening agents, yeast, baker's, compressed
    "Gelatina in fogli": 169599,         # Gelatins, dry powder, unsweetened
    "Pasta di pistacchio": 170184,       # Nuts, pistachio nuts, raw (base pistacchio)
    "coriandolo fresco": 169997,         # Coriander (cilantro) leaves, raw
    "semolino": 169715,                  # Semolina, enriched
    "ricotta di pecora": 170851,         # Cheese, ricotta, whole milk (generico, pecora assente in USDA)
    "latte in polvere scremato": 170877, # Milk, dry, nonfat, regular
    "olio di arachide": 171410,          # Oil, peanut, salad or cooking
    "olio di sesamo": 171016,            # Oil, sesame, salad or cooking
    "tuorlo d'uovo": 172184,             # Egg, yolk, raw, fresh
    "amido di mais": 169698,             # Cornstarch
    "ceci secchi": 173756,               # Chickpeas, mature seeds, raw
    "latte intero fresco": 172217,       # Milk, whole, 3.25% milkfat
    "succo di lime fresco": 168156,      # Lime juice, raw
    "cavolo cinese": 169979,             # Cabbage, chinese (pe-tsai), raw
    "cipollotto": 170005,                # Onions, spring or scallions, raw
    "Riso Carnaroli": 169760,            # Rice, white, medium-grain, raw (generico chicco medio)
    "succo di ananas": 168187,           # Pineapple juice, unsweetened
    "fave secche": 175205,               # Broadbeans (fava), mature seeds, raw
    "olio di girasole": 171025,          # Oil, sunflower
    "miele millefiori": 169640,          # Honey
    "semi di lino": 169414,              # Seeds, flaxseed
    "farina di riso": 169714,            # Rice flour, white, unenriched
    "brodo di pollo": 172884,            # Soup, stock, chicken, home-prepared
    "strutto": 171401,                   # Lard
    "Riso Basmati": 169756,              # Rice, white, long-grain, raw
    "spalla di maiale": 167843,          # Pork, fresh, shoulder, whole, raw
    "farina 0": 169761,                  # Wheat flour, white, all-purpose, unenriched
    "cardamomo verde": 170919,           # Spices, cardamom
    "buttermilk": 170874,                # Milk, buttermilk, cultured, lowfat
    "latte di cocco": 170172,            # Nuts, coconut milk, raw
    "Succo di pompelmo": 173039,         # Grapefruit juice, white, raw
    "cipolla rossa": 790577,             # Onions, red, raw (Foundation)
    "riso Arborio": 169760,              # Rice, white, medium-grain, raw (generico chicco medio)
    "Espresso": 171891,                  # Beverages, coffee, espresso
    "semi di papavero": 171330,          # Spices, poppy seed
    "finocchietto (semi di finocchio)": 171323,  # Spices, fennel seed
    "uvetta sultanina": 168164,          # Raisins, golden, seedless
    "salsa hoisin": 172886,              # Sauce, hoisin, ready-to-serve
    "Riso per sushi": 168931,            # Rice, white, short-grain, raw
})
# --- acido (pH) per gli stessi ingredienti, 2026-11-01. Valori rappresentativi da fonti
# canoniche aperte (tabella pH FDA, Clemson, EngineeringToolbox). Oli/grassi puri esclusi
# (nessun pH acquoso). Saltati dove la fonte dava range troppo ampi o mancava.
_PH_CORE.update({
    "Lievito di birra": 5.65, "lievito di birra fresco": 5.65, "Gelatina in fogli": 6.1,
    "gamberi": 6.8, "tuorlo d'uovo": 6.1, "ceci secchi": 6.5, "latte intero fresco": 6.6,
    "succo di lime fresco": 2.2, "cipollotto": 6.2, "Riso Carnaroli": 6.4, "Riso Basmati": 6.4,
    "riso Arborio": 6.4, "Riso per sushi": 6.4, "farina di riso": 6.3, "succo di ananas": 3.5,
    "miele millefiori": 3.9, "brodo di pollo": 5.8, "farina 0": 6.2, "semolino": 6.2,
    "buttermilk": 4.6, "latte di cocco": 6.6, "Succo di pompelmo": 3.1, "cipolla rossa": 5.5,
    "Espresso": 5.0, "uvetta sultanina": 3.9, "spalla di maiale": 5.6,
})
# --- umami (glutammato libero, mg/100g), 2026-11-01. Da Umami Information Center + White
# Paper (Ninomiya). Solo valori documentati; 0 sui grassi puri (nessun amminoacido libero).
_GLU_CORE.update({
    "gamberi": 120, "cavolo cinese": 50, "cipollotto": 30, "cipolla rossa": 30,
    "tuorlo d'uovo": 46, "latte intero fresco": 1, "spalla di maiale": 10,
    "olio di arachide": 0, "olio di sesamo": 0, "olio di girasole": 0, "strutto": 0,
})

# --- agganci fissi aggiuntivi (nodi canonici corretti, verificati col dry-run) ---
_USDA_NODO_FISSO.update({
    "farina": "ing-base-farina",
    "mandorle": "ahn_almond",
})

# --- USDA gusti A BLOCCHI (fill-only): evita il timeout, completa dolce/salato/grasso sui nuovi ---
@bp.route("/v1/criteri/usda-gusti-blocco", methods=["GET", "POST"])
def criteri_usda_gusti_blocco():
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    applica = (request.args.get("conferma") or "") == "applica"
    if applica and not _admin_ok():
        return jsonify({"errore": "scrittura: non autorizzato"}), 403
    key = os.environ.get("USDA_API_KEY", "")
    if not key:
        return jsonify({"errore": "USDA_API_KEY non impostata"}), 503
    # tutto=1: un link solo. Processa l'intero core ma SALTA chi ha gia' i 3 assi
    # (niente chiamata USDA), con un tetto di tempo per non andare in timeout. Se avanza
    # roba, basta ricliccare lo STESSO link: i gia'-fatti si saltano e riprende dai mancanti.
    import time as _time
    tutto = (request.args.get("tutto") or "") in ("1", "true", "si")
    try:
        da = int(request.args.get("da") or 0)
        a = int(request.args.get("a") or 12)
    except ValueError:
        da, a = 0, 12
    voci_sorted = sorted(_USDA_CORE.items())
    voci = voci_sorted if tutto else voci_sorted[da:a]
    righe = []
    scritti = 0
    saltati_completi = 0
    rimasti_per_tempo = 0
    t0 = _time.time()
    BUDGET = 18  # secondi (sotto il timeout di Railway)
    try:
        with connessione() as conn:
            cur = conn.cursor()
            for i, (nome_it, fdc) in enumerate(voci):
                if tutto and _time.time() - t0 > BUDGET:
                    rimasti_per_tempo = len(voci) - i
                    break
                r = {"ingrediente": nome_it, "fdc_id": fdc}
                fisso = _USDA_NODO_FISSO.get(nome_it)
                nodo = None
                if fisso:
                    cur.execute("SELECT id, name FROM nodes WHERE id=%s", (fisso,))
                    rr = cur.fetchone()
                    if rr:
                        nodo = (rr[0], rr[1])
                if not nodo:
                    nodo = _risolvi_nodo(cur, nome_it)
                if not nodo:
                    r["stato"] = "nodo non trovato"
                    righe.append(r)
                    continue
                r["nodo"] = nodo[0]
                # SALTA i gia' completi PRIMA della chiamata USDA (e' la parte lenta)
                cur.execute("SELECT data FROM nodes WHERE id=%s", (nodo[0],))
                row = cur.fetchone()
                dd = row[0] if (row and isinstance(row[0], dict)) else (_json.loads(row[0]) if (row and row[0]) else {})
                prop = dd.get("proprieta") or {}
                if tutto and all(k in prop for k in ("dolce", "salato", "grasso")):
                    saltati_completi += 1
                    continue
                try:
                    nutr = _usda_nutrienti(fdc, key)
                except Exception as e:
                    r["stato"] = "USDA errore: " + _testo_errore(e)
                    righe.append(r)
                    continue
                dolce = _scala(nutr["zuccheri_g"], _ANCORE_DOLCE)
                salato = _scala(nutr["sodio_mg"], _ANCORE_SALATO)
                grasso = _scala(nutr["grassi_g"], _ANCORE_GRASSO)
                r["derivato"] = {"dolce": dolce, "salato": salato, "grasso": grasso}
                if applica:
                    fonti = dd.get("proprieta_fonti") or {}
                    for asse, val, base in (("dolce", dolce, f"zuccheri {nutr['zuccheri_g']}g/100g"),
                                            ("salato", salato, f"sodio {nutr['sodio_mg']}mg/100g"),
                                            ("grasso", grasso, f"grassi {nutr['grassi_g']}g/100g")):
                        if val is not None and asse not in prop:
                            prop[asse] = val
                            fonti[asse] = {"stato": "derivato", "fonte": f"USDA FDC {fdc}", "base": base}
                    dd["proprieta"] = prop
                    dd["proprieta_fonti"] = fonti
                    cur.execute("UPDATE nodes SET data=%s WHERE id=%s", (_json.dumps(dd, ensure_ascii=False), nodo[0]))
                    scritti += 1
                    r["stato"] = "scritto"
                righe.append(r)
            if applica:
                conn.commit()
            cur.close()
        out = {"modo": "APPLICATO" if applica else "DRY-RUN",
               "fetta": "tutto" if tutto else f"{da}:{a}",
               "totale_core": len(_USDA_CORE), "scritti": scritti,
               "gia_completi_saltati": saltati_completi, "righe": righe}
        if tutto:
            if rimasti_per_tempo:
                out["rimasti"] = rimasti_per_tempo
                out["continua"] = "Riclicca lo STESSO link per finire i rimasti."
            else:
                out["completato"] = "Finito: nessun ingrediente mancante."
        return jsonify(out)
    except Exception as e:
        return _errore(e)

# --- FASE 2: BILANCIAMENTO (lettura degli assi, non verdetto) ---------------------
_BILANCIA = {
    "grasso": ["acido", "amaro"],
    "acido":  ["dolce", "grasso"],
    "dolce":  ["acido", "amaro"],
    "salato": ["acido", "dolce"],
    "amaro":  ["dolce", "grasso"],
    "umami":  ["acido"],
}


def _alti_in_asse(cur, asse, escludi_id, soglia=6.0, limite=6):
    cur.execute(
        """SELECT n.name, (n.data->'proprieta'->>%s)::float AS v
           FROM nodes n
           WHERE n.type IN ('Ingrediente','Prodotto')
             AND n.id <> %s
             AND (n.data->>'visibility') IS DISTINCT FROM 'hidden'
             AND (n.data->'proprieta' ? %s)
             AND (n.data->'proprieta'->>%s) ~ '^[0-9.]+$'
             AND (n.data->'proprieta'->>%s)::float >= %s
           ORDER BY v DESC LIMIT %s""",
        (asse, escludi_id, asse, asse, asse, soglia, limite))
    return [{"ingrediente": r[0], "valore": round(float(r[1]), 1)} for r in cur.fetchall()]


@bp.route("/v1/criteri/bilancio/<ingrediente>", methods=["GET"])
def criteri_bilancio(ingrediente):
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    try:
        with connessione() as conn:
            cur = conn.cursor()
            nodo = _risolvi_nodo(cur, ingrediente)
            if not nodo:
                cur.close()
                return jsonify({"errore": f"ingrediente '{ingrediente}' non trovato"}), 404
            cur.execute("SELECT data FROM nodes WHERE id=%s", (nodo[0],))
            row = cur.fetchone()
            dd = row[0] if (row and isinstance(row[0], dict)) else (_json.loads(row[0]) if (row and row[0]) else {})
            prop = dd.get("proprieta") or {}
            assi = {}
            for k in ("dolce", "salato", "acido", "amaro", "umami", "grasso", "piccante", "alcolico"):
                v = prop.get(k)
                if isinstance(v, (int, float)):
                    assi[k] = round(float(v), 1)
            if not assi:
                cur.close()
                return jsonify({"ingrediente": nodo[1], "nodo": nodo[0], "nota": "nessun profilo gusto ancora"})
            dominanti = sorted([a for a, v in assi.items() if v >= 6.0], key=lambda a: -assi[a])
            bilancio = []
            visti = set()
            for asse in dominanti:
                for serve in _BILANCIA.get(asse, []):
                    if serve in visti:
                        continue
                    visti.add(serve)
                    partner = _alti_in_asse(cur, serve, nodo[0])
                    if partner:
                        bilancio.append({"perche": f"{nodo[1]} e' {asse} {assi[asse]} -> {serve} per bilanciare",
                                         "asse_che_serve": serve, "partner": partner})
            cur.close()
        return jsonify({"ingrediente": nodo[1], "nodo": nodo[0], "profilo_gusto": assi,
                        "assi_dominanti": dominanti or ["(nessun asse >= 6)"], "bilanciamento": bilancio,
                        "nota": "Lettura degli assi: ipotesi da verificare al banco, non un verdetto."})
    except Exception as e:
        return _errore(e)

# --- ESTENSIONE CORE 2: altri ingredienti (frutta, latticini, cereali, carni, fermentati) ---
_USDA_CORE.update({
    "pompelmo": 169106, "melograno": 169134, "mango": 169910, "pera": 169943,
    "uva": 174683, "cheddar": 173414, "panna acida": 170862, "farina di segale": 2512375,
    "farina di avena": 173903, "orzo": 169700, "pollo": 171477, "maiale": 167903,
    "tonno": 175159, "gamberi": 175178, "acciughe": 174178, "cetriolo": 168409,
    "peperone": 170108, "sciroppo d'acero": 169661,
    # "aceto di mele" RIMOSSO: era agganciato per errore a 173468 (= Salt, table) -> scriveva
    # salato 10 sull'aceto. L'aceto ha dolce/salato/grasso ~0: meglio vuoto che un dato falso.
    "crauti": 169279, "miso": 172444, "nocciole": 170581, "noci": 170187,
    "zenzero": 169231, "cannella": 171320, "pepe nero": 170931,
})
_PH_CORE.update({
    "pompelmo": 3.3, "melograno": 3.0, "mango": 4.6, "pera": 3.9, "uva": 3.5,
    "cheddar": 5.3, "panna acida": 4.5, "farina di segale": 6.0, "farina di avena": 6.3,
    "orzo": 6.5, "pollo": 6.0, "maiale": 5.9, "tonno": 5.8, "gamberi": 7.0,
    "acciughe": 6.0, "cetriolo": 5.5, "peperone": 5.0, "aceto di mele": 3.0,
    "crauti": 3.5, "miso": 5.0, "nocciole": 6.0, "noci": 5.5, "zenzero": 5.6,
    "cannella": 5.0, "pepe nero": 6.0, "sciroppo d'acero": 5.5,
})
_GLU_CORE.update({
    "pompelmo": 20, "melograno": 10, "mango": 20, "pera": 10, "uva": 20,
    "cheddar": 180, "panna acida": 10, "farina di segale": 30, "farina di avena": 20,
    "orzo": 30, "pollo": 20, "maiale": 10, "tonno": 30, "gamberi": 120,
    "acciughe": 300, "cetriolo": 30, "peperone": 50, "sciroppo d'acero": 0,
    "aceto di mele": 0, "crauti": 50, "miso": 200, "nocciole": 40, "noci": 40,
    "zenzero": 20, "cannella": 0, "pepe nero": 0,
})

# --- aggancio fisso: nocciole (nodo canonico, non la farina) ---
_USDA_NODO_FISSO.update({"nocciole": "ahn_hazelnut"})

# --- FASE 2.1: BILANCIO + AROMA (unisce i due strati) ----------
def _condivisi_con(cur, target_id, partner_nome):
    cur.execute(
        """SELECT COUNT(DISTINCT b.to_id)
           FROM edges a JOIN edges b ON a.to_id=b.to_id AND b.relation='contiene_composto'
           JOIN nodes n ON n.id=b.from_id
           WHERE a.from_id=%s AND a.relation='contiene_composto' AND LOWER(n.name)=LOWER(%s)""",
        (target_id, partner_nome))
    r = cur.fetchone()
    return int(r[0]) if r and r[0] else 0


@bp.route("/v1/criteri/bilancio-aroma/<ingrediente>", methods=["GET"])
def criteri_bilancio_aroma(ingrediente):
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    try:
        with connessione() as conn:
            cur = conn.cursor()
            nodo = _risolvi_nodo(cur, ingrediente)
            if not nodo:
                cur.close()
                return jsonify({"errore": f"'{ingrediente}' non trovato"}), 404
            cur.execute("SELECT data FROM nodes WHERE id=%s", (nodo[0],))
            row = cur.fetchone()
            dd = row[0] if (row and isinstance(row[0], dict)) else (_json.loads(row[0]) if (row and row[0]) else {})
            prop = dd.get("proprieta") or {}
            assi = {k: round(float(prop[k]), 1) for k in ("dolce", "salato", "acido", "amaro", "umami", "grasso", "piccante", "alcolico")
                    if isinstance(prop.get(k), (int, float))}
            if not assi:
                cur.close()
                return jsonify({"ingrediente": nodo[1], "nota": "nessun profilo gusto"})
            dominanti = sorted([a for a, v in assi.items() if v >= 6.0], key=lambda a: -assi[a])
            out = []
            visti = set()
            for asse in dominanti:
                for serve in _BILANCIA.get(asse, []):
                    if serve in visti:
                        continue
                    visti.add(serve)
                    partner = _alti_in_asse(cur, serve, nodo[0], limite=10)
                    for p in partner:
                        p["aroma_condiviso"] = _condivisi_con(cur, nodo[0], p["ingrediente"])
                    # Il bilancio si regge sul MERITO del gusto: ordina per forza dell'asse,
                    # NON riordinato dall'aroma (l'aroma resta solo come informazione in piu').
                    partner.sort(key=lambda x: -x["valore"])
                    forti = [p for p in partner if p["aroma_condiviso"] > 0][:5]
                    solo_bil = [p for p in partner if p["aroma_condiviso"] == 0][:4]
                    out.append({
                        "perche": f"{nodo[1]} e' {asse} {assi[asse]} -> {serve} per bilanciare",
                        "bilanciano_e_condividono_aroma": forti,
                        "bilanciano_soltanto": [p["ingrediente"] for p in solo_bil],
                    })
            cur.close()
        return jsonify({
            "ingrediente": nodo[1], "nodo": nodo[0], "profilo_gusto": assi,
            "assi_dominanti": dominanti or ["(nessuno >= 6)"],
            "bilancio_aroma": out,
            "nota": "Chi BILANCIA e CONDIVIDE AROMA e' il piu' forte. Ipotesi da verificare, non verdetto.",
        })
    except Exception as e:
        return _errore(e)

# --- CREAZIONE UNIFICATA: tutto per costruire attorno a un ingrediente ------------
@bp.route("/v1/criteri/costruisci/<ingrediente>", methods=["GET"])
def criteri_costruisci(ingrediente):
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    try:
        with connessione() as conn:
            cur = conn.cursor()
            nodo = _risolvi_nodo(cur, ingrediente)
            if not nodo:
                cur.close()
                return jsonify({"errore": f"'{ingrediente}' non trovato"}), 404
            cur.execute("SELECT data FROM nodes WHERE id=%s", (nodo[0],))
            row = cur.fetchone()
            dd = row[0] if (row and isinstance(row[0], dict)) else (_json.loads(row[0]) if (row and row[0]) else {})
            prop = dd.get("proprieta") or {}
            assi = {k: round(float(prop[k]), 1) for k in ("dolce", "salato", "acido", "amaro", "umami", "grasso", "piccante", "alcolico")
                    if isinstance(prop.get(k), (int, float))}
            try:
                aroma = _base_aromatica(cur, nodo[0], nodo[1], limit=6)
            except Exception:
                aroma = []
            aroma_out = [{"ingrediente": a.get("ingrediente"), "perche": a.get("perche")} for a in aroma]
            dominanti = sorted([a for a, v in assi.items() if v >= 6.0], key=lambda a: -assi[a])
            bil = []
            visti = set()
            for asse in dominanti:
                for serve in _BILANCIA.get(asse, []):
                    if serve in visti:
                        continue
                    visti.add(serve)
                    partner = _alti_in_asse(cur, serve, nodo[0], limite=10)
                    for p in partner:
                        p["aroma_condiviso"] = _condivisi_con(cur, nodo[0], p["ingrediente"])
                    partner.sort(key=lambda x: (-x["aroma_condiviso"], -x["valore"]))
                    forti = [p["ingrediente"] for p in partner if p["aroma_condiviso"] > 0][:5]
                    altri = [p["ingrediente"] for p in partner if p["aroma_condiviso"] == 0][:3]
                    bil.append({"serve": serve, "motivo": f"{asse} {assi[asse]}",
                                "aroma_e_bilancio": forti, "solo_bilancio": altri})
            cur.close()
        return jsonify({
            "ingrediente": nodo[1], "nodo": nodo[0],
            "profilo_gusto": assi or "(profilo non ancora mappato)",
            "partner_aroma": aroma_out,
            "bilancio": bil,
            "nota": "Aroma + gusto + bilancio in una vista. Chi torna in entrambi e' il piu' forte. Ipotesi da verificare.",
        })
    except Exception as e:
        return _errore(e)

# --- FASE 2.2: SINERGIA UMAMI (glutammato x nucleotidi) ---
_NUCLEOTIDI = {
    "manzo": "inosinato", "maiale": "inosinato", "pollo": "inosinato", "salmone": "inosinato",
    "tonno": "inosinato", "gamberi": "inosinato", "acciughe": "inosinato", "prosciutto": "inosinato",
    "katsuobushi": "inosinato", "bonito": "inosinato", "sardine": "inosinato",
    "funghi secchi": "guanilato", "shiitake essiccato": "guanilato", "porcini": "guanilato",
    "funghi": "guanilato", "shiitake": "guanilato",
}
_GLUTAMMATO_RICCHI = {
    "pomodoro", "parmigiano", "cheddar", "miso", "salsa di soia", "colatura", "kombu",
    "piselli", "mais", "aglio", "alga",
}


@bp.route("/v1/criteri/umami-sinergia/<ingrediente>", methods=["GET"])
def criteri_umami_sinergia(ingrediente):
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    il = (ingrediente or "").strip().lower()
    glu = _GLU_CORE.get(il, 0)
    e_glutammato = (il in _GLUTAMMATO_RICCHI) or (glu >= 120)
    e_nucleotide = il in _NUCLEOTIDI
    partner = []
    if e_glutammato:
        partner = [{"ingrediente": k, "tipo": v} for k, v in _NUCLEOTIDI.items()]
        ruolo = "glutammato"
        spiega = f"'{ingrediente}' e' ricco di GLUTAMMATO. Abbinalo a una sorgente di NUCLEOTIDI: la sinergia moltiplica l'umami (fino a ~8x)."
    elif e_nucleotide:
        partner = [{"ingrediente": k, "tipo": "glutammato"} for k in sorted(_GLUTAMMATO_RICCHI)]
        ruolo = _NUCLEOTIDI[il]
        spiega = f"'{ingrediente}' e' ricco di {ruolo.upper()} (nucleotide). Abbinalo a una sorgente di GLUTAMMATO: la sinergia moltiplica l'umami."
    else:
        ruolo = "nessuna famiglia forte"
        spiega = f"'{ingrediente}' non e' sorgente forte di glutammato ne' nucleotidi: la sinergia umami non e' la sua leva."
    return jsonify({
        "ingrediente": ingrediente, "famiglia_umami": ruolo, "spiegazione": spiega,
        "partner_sinergia": partner,
        "esempi_classici": ["pomodoro+acciuga", "carne+pomodoro (ragu)", "brodo+funghi secchi", "dashi (kombu+katsuobushi)"],
        "nota": "Sinergia glutammato x nucleotidi: fatto di scienza alimentare. Liste curate da letteratura.",
    })

# --- COPERTURA DATI: la mappa dei buchi (read-only) ---
@bp.route("/v1/criteri/copertura", methods=["GET"])
def criteri_copertura():
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    try:
        with connessione() as conn:
            cur = conn.cursor()
            # Universo onesto: esclude le scorie `solo_motore` (voci tecniche del
            # flavor network, es. "bell_pepper", che hanno composti ma mai gusto).
            # Tenute dentro gonfiano il denominatore e diluiscono la %. Si tiene solo
            # quando il campo è NULL (chiave assente o valore JSON null).
            base = ("FROM nodes n WHERE n.type IN ('Ingrediente','Prodotto') "
                    "AND (n.data->>'visibility') IS DISTINCT FROM 'hidden' "
                    "AND (n.data->>'solo_motore') IS NULL")
            def c(extra, params=()):
                cur.execute(f"SELECT COUNT(*) {base} {extra}", params)
                return cur.fetchone()[0]
            totale = c("")
            gusto = c("AND n.data ? 'proprieta' AND (n.data->'proprieta') ?| "
                      "array['dolce','salato','acido','amaro','umami','grasso']")
            sci = c("AND n.data ? 'nome_scientifico' AND length(n.data->>'nome_scientifico') > 0")
            foto = c("AND n.data ? 'immagine' AND length(n.data->>'immagine') > 0")
            comp = c("AND EXISTS (SELECT 1 FROM edges e WHERE e.from_id=n.id AND e.relation='contiene_composto')")
            cur.close()
        def pct(x):
            return round(100.0 * x / totale, 1) if totale else 0
        return jsonify({
            "totale_ingredienti": totale,
            "profilo_gusto": {"n": gusto, "pct": pct(gusto)},
            "nome_scientifico": {"n": sci, "pct": pct(sci)},
            "foto": {"n": foto, "pct": pct(foto)},
            "composti": {"n": comp, "pct": pct(comp)},
            "nota": "Mappa di copertura: dove sono i buchi.",
            "nota_denominatore": ("esclusi i nodi solo_motore (voci tecniche non "
                                  "consultabili): non entrano nel denominatore, così la % è onesta."),
        })
    except Exception as e:
        return _errore(e)

# --- COPERTURA: NOMI SCIENTIFICI (binomi certi) ---
_SCIENTIFICO = {
    "pomodoro": "Solanum lycopersicum", "limone": "Citrus limon", "lime": "Citrus aurantiifolia",
    "mela": "Malus domestica", "fragola": "Fragaria x ananassa", "aglio": "Allium sativum",
    "cipolla": "Allium cepa", "carota": "Daucus carota", "patata": "Solanum tuberosum",
    "spinaci": "Spinacia oleracea", "basilico": "Ocimum basilicum", "menta": "Mentha",
    "timo": "Thymus vulgaris", "rosmarino": "Salvia rosmarinus", "salvia": "Salvia officinalis",
    "origano": "Origanum vulgare", "zafferano": "Crocus sativus", "cardamomo": "Elettaria cardamomum",
    "cumino": "Cuminum cyminum", "coriandolo": "Coriandrum sativum", "pepe nero": "Piper nigrum",
    "zenzero": "Zingiber officinale", "cannella": "Cinnamomum verum", "garofano": "Syzygium aromaticum",
    "noce moscata": "Myristica fragrans", "vaniglia": "Vanilla planifolia", "mandorle": "Prunus dulcis",
    "nocciole": "Corylus avellana", "noci": "Juglans regia", "cacao": "Theobroma cacao",
    "caffe": "Coffea arabica", "mango": "Mangifera indica", "pera": "Pyrus communis",
    "uva": "Vitis vinifera", "banana": "Musa", "arancia": "Citrus sinensis",
    "pompelmo": "Citrus paradisi", "ananas": "Ananas comosus", "melograno": "Punica granatum",
    "champignon": "Agaricus bisporus", "shiitake": "Lentinula edodes", "porcini": "Boletus edulis",
    "finferli": "Cantharellus cibarius", "riso": "Oryza sativa", "orzo": "Hordeum vulgare",
    "farina": "Triticum aestivum", "farina di segale": "Secale cereale", "farina di avena": "Avena sativa",
    "manzo": "Bos taurus", "maiale": "Sus scrofa domesticus", "pollo": "Gallus gallus domesticus",
    "salmone": "Salmo salar", "tonno": "Thunnus", "acciughe": "Engraulis encrasicolus",
    "olio di oliva": "Olea europaea", "friarielli": "Brassica rapa subsp. sylvestris",
    "manioca": "Manihot esculenta", "scarola": "Cichorium endivia", "cicoria": "Cichorium intybus",
    "daikon": "Raphanus sativus", "cetriolo": "Cucumis sativus", "peperone": "Capsicum annuum",
    "melanzana": "Solanum melongena", "zucchero": "Beta vulgaris / Saccharum officinarum",
}


@bp.route("/v1/criteri/nomi-scientifici", methods=["GET", "POST"])
def criteri_nomi_scientifici():
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    applica = (request.args.get("conferma") or "") == "applica"
    if applica and not _admin_ok():
        return jsonify({"errore": "scrittura: non autorizzato"}), 403
    righe = []
    scritti = 0
    try:
        with connessione() as conn:
            cur = conn.cursor()
            for nome_it, binomio in sorted(_SCIENTIFICO.items()):
                r = {"ingrediente": nome_it, "binomio": binomio}
                fisso = _USDA_NODO_FISSO.get(nome_it)
                nodo = None
                if fisso:
                    cur.execute("SELECT id, name FROM nodes WHERE id=%s", (fisso,))
                    rr = cur.fetchone()
                    if rr:
                        nodo = (rr[0], rr[1])
                if not nodo:
                    nodo = _risolvi_nodo(cur, nome_it)
                if not nodo:
                    r["stato"] = "nodo non trovato"
                    righe.append(r)
                    continue
                r["nodo"] = nodo[0]
                if applica:
                    cur.execute("SELECT data FROM nodes WHERE id=%s", (nodo[0],))
                    row = cur.fetchone()
                    dd = row[0] if (row and isinstance(row[0], dict)) else (_json.loads(row[0]) if (row and row[0]) else {})
                    if not (dd.get("nome_scientifico") or "").strip():
                        dd["nome_scientifico"] = binomio
                        cur.execute("UPDATE nodes SET data=%s WHERE id=%s", (_json.dumps(dd, ensure_ascii=False), nodo[0]))
                        scritti += 1
                        r["stato"] = "scritto"
                    else:
                        r["stato"] = "gia presente"
                righe.append(r)
            if applica:
                conn.commit()
            cur.close()
        return jsonify({"modo": "APPLICATO" if applica else "DRY-RUN", "scritti": scritti, "righe": righe})
    except Exception as e:
        return _errore(e)

# --- FIX: garofano = spezia Syzygium (nodo ahn_clove), non fiore Dianthus ---
_USDA_NODO_FISSO["garofano"] = "ahn_clove"


# --- DIAGNOSTICO (sola lettura): ingredienti USATI senza profilo gusto ---
@bp.route("/v1/criteri/gusto-da-fare", methods=["GET"])
def criteri_gusto_da_fare():
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT n.id, n.name, COUNT(e.from_id) AS usi
                FROM nodes n
                JOIN edges e ON e.to_id = n.id AND e.relation = 'usa_reagente'
                WHERE n.type IN ('Ingrediente','Prodotto')
                GROUP BY n.id, n.name
                ORDER BY usi DESC
            """)
            usati = cur.fetchall()
            da_fare = []
            coperti = 0
            for rid, nome, usi in usati:
                cur.execute("SELECT data FROM nodes WHERE id=%s", (rid,))
                row = cur.fetchone()
                dd = row[0] if (row and isinstance(row[0], dict)) else (_json.loads(row[0]) if (row and row[0]) else {})
                prop = dd.get("proprieta") or {}
                assi = [k for k in ("dolce","salato","acido","amaro","umami","grasso","piccante","alcolico") if isinstance(prop.get(k),(int,float))]
                if assi:
                    coperti += 1
                else:
                    da_fare.append({"nodo": rid, "nome": nome, "usato_in": usi})
            cur.close()
        return jsonify({
            "usati_totali": len(usati),
            "con_gusto": coperti,
            "senza_gusto": len(da_fare),
            "da_fare": da_fare[:80],
            "nota": "Ingredienti usati nei protocolli ma senza gusto, ordinati per frequenza d'uso.",
        })
    except Exception as e:
        return _errore(e)

# --- COPERTURA GUSTO: nodi-base piu usati (USDA verificato, pin esatto) ---
_USDA_CORE.update({
    "olio": 171413,
    "latte intero": 171265,
    "zucchero a velo": 169655,
    "destrosio": 169655,
})
_USDA_NODO_FISSO.update({
    "olio": "ing-base-olio",
    "latte intero": "ing-latte-intero",
    "zucchero a velo": "ing-zucchero-a-velo",
    "destrosio": "ing-destrosio",
})

# --- COPERTURA GUSTO 2: nodi usati, riuso valori verificati, pin esatto ---
_USDA_CORE.update({
    "cioccolato": 170272,
    "caffe espresso": 171890,
    "albumi": 172183,
    "panna fresca": 2346386,
    "mandorle intere": 170567,
})
_PH_CORE.update({
    "cioccolato": 5.5, "caffe espresso": 5.0, "albumi": 9.0,
    "panna fresca": 6.6, "mandorle intere": 6.5,
    "succo di limone": 2.3, "succo di lime": 2.4,
})
_GLU_CORE.update({
    "cioccolato": 50, "caffe espresso": 20, "albumi": 20,
    "panna fresca": 5, "mandorle intere": 40,
    "succo di limone": 3, "succo di lime": 3,
})
# --- ONDATA INGREDIENTI CUCINA 1 (ortaggi/frutta/erbe), 2026-11-01 -------------------
# Gusto per i nuovi ingredienti della prima ondata. fdc_id verificati su USDA FDC;
# pH da Clemson/EngineeringToolbox; glutammato da Umami Information Center. Solo le voci
# NON gia' mappate: i 47 ingredienti comuni gia' presenti sono stati saltati (non si
# sovrascrive una mappatura esistente). I NODI li crea l'importer ingredienti-cucina.
_USDA_CORE.update({
    "cavolo verza": 170388, "cavolo rosso": 169977, "cavolo cappuccio": 169975,
    "patata dolce": 168482, "rapa": 170465, "barbabietola": 169145, "ravanello": 169276,
    "peperone rosso": 170108, "peperone verde": 170427, "peperoncino": 170106,
    "fagiolini": 169961, "fave fresche": 170377, "cime di rapa": 170381,
    "lattuga romana": 169247, "lattuga iceberg": 169248, "cavolini di bruxelles": 170383,
    "sedano rapa": 170400, "pastinaca": 170417, "albicocca": 171697, "susina": 169949,
    "lampone": 167755, "mirtillo": 171711, "mora": 173946, "fico": 173021, "kaki": 169941,
    "kiwi": 168153, "papaya": 169926, "avocado": 171705, "dattero": 168191,
    "mela cotogna": 168163, "nespola": 169908, "ribes rosso": 173964, "mandarino": 169105,
    "anguria": 167765, "melone": 169092, "menta romana": 173475, "erba cipollina": 169994,
    "aneto": 172233, "coriandolo": 169997,
})
_PH_CORE.update({
    "melanzana": 4.9, "cavolo cappuccio": 6.0, "ravanello": 6.0, "peperone rosso": 5.1,
    "peperone verde": 5.6, "peperoncino": 5.1, "fagiolini": 5.6, "funghi champignon": 6.4,
    "cavolini di bruxelles": 6.2, "pastinaca": 5.5, "susina": 4.0, "mora": 4.2,
    "kaki": 4.6, "papaya": 5.6, "avocado": 6.4,
})
_GLU_CORE.update({
    "broccolo": 45, "sedano": 25, "cavolo cappuccio": 40, "patata dolce": 60,
    "asparago": 40, "piselli": 110, "fave fresche": 70, "mais": 90,
})
_USDA_NODO_FISSO.update({
    "cioccolato": "ing-base-cioccolato",
    "caffe espresso": "prod_caffe_espresso",
    "albumi": "ing-albumi",
    "panna fresca": "ing-panna-fresca-35",
    "mandorle intere": "ing-mandorle",
    "succo di limone": "fis_lemon_juice",
    "succo di lime": "fis_lime_juice",
})
_BILANCIA["piccante"] = ["grasso", "dolce", "acido"]


# --- COPERTURA PICCANTE (7o asse): Scoville per i peperoncini, pungenza stimata per le spezie ---
_PICCANTE_CORE = {
    "peperoncino":           {"v": 6.5, "stato": "derivato", "base": "Scoville ~30-50k (medio)",  "nodo": "ai_peperoncino"},
    "peperoncino habanero":  {"v": 9.0, "stato": "derivato", "base": "Scoville ~150-350k",         "nodo": "ing-peperoncino-habanero"},
    "peperoncino calabrese": {"v": 6.0, "stato": "derivato", "base": "Scoville ~25-40k",           "nodo": "ing-peperoncino-calabrese"},
    "pepe nero":             {"v": 3.5, "stato": "stimato",  "base": "piperina, pungenza moderata", "nodo": "ing-pepe-nero-in-pasticceria"},
    "pepe bianco":           {"v": 3.5, "stato": "stimato",  "base": "piperina",                   "nodo": None},
    "zenzero":               {"v": 3.0, "stato": "stimato",  "base": "gingerolo",                  "nodo": None},
    "senape":                {"v": 5.0, "stato": "stimato",  "base": "isotiocianato di allile",    "nodo": None},
    "rafano":                {"v": 7.0, "stato": "stimato",  "base": "isotiocianato, molto pungente", "nodo": None},
    "wasabi":                {"v": 7.5, "stato": "stimato",  "base": "isotiocianato",              "nodo": None},
}

@bp.route("/v1/criteri/piccante", methods=["GET", "POST"])
def criteri_piccante():
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    applica = (request.args.get("conferma") or "") == "applica"
    if applica and not _admin_ok():
        return jsonify({"errore": "scrittura: non autorizzato"}), 403
    righe = []
    scritti = 0
    try:
        with connessione() as conn:
            cur = conn.cursor()
            for nome_it, info in sorted(_PICCANTE_CORE.items()):
                r = {"ingrediente": nome_it, "piccante": info["v"], "stato_dato": info["stato"]}
                nodo = None
                if info.get("nodo"):
                    cur.execute("SELECT id, name FROM nodes WHERE id=%s", (info["nodo"],))
                    rr = cur.fetchone()
                    if rr:
                        nodo = (rr[0], rr[1])
                if not nodo:
                    nodo = _risolvi_nodo(cur, nome_it)
                if not nodo:
                    r["stato"] = "nodo non trovato"
                    righe.append(r); continue
                r["nodo"] = nodo[0]
                if applica:
                    cur.execute("SELECT data FROM nodes WHERE id=%s", (nodo[0],))
                    row = cur.fetchone()
                    dd = row[0] if (row and isinstance(row[0], dict)) else (_json.loads(row[0]) if (row and row[0]) else {})
                    prop = dd.get("proprieta") or {}
                    meta = dd.get("proprieta_meta") or {}
                    cur_v = prop.get("piccante")
                    if not isinstance(cur_v, (int, float)) or cur_v == 0:
                        prop["piccante"] = info["v"]
                        meta["piccante"] = {"stato": info["stato"], "fonte": "Scoville/pungenza", "grezzo": info["base"]}
                        dd["proprieta"] = prop
                        dd["proprieta_meta"] = meta
                        cur.execute("UPDATE nodes SET data=%s WHERE id=%s", (_json.dumps(dd, ensure_ascii=False), nodo[0]))
                        scritti += 1
                        r["stato"] = "scritto"
                    else:
                        r["stato"] = "gia presente"
                righe.append(r)
            if applica:
                conn.commit()
            cur.close()
        return jsonify({"modo": "APPLICATO" if applica else "DRY-RUN", "scritti": scritti, "righe": righe})
    except Exception as e:
        return _errore(e)

# --- FIX senape: non alliaria (garlic mustard) ma senape vera + semi ---
_PICCANTE_CORE["senape"]["nodo"] = "ahn_mustard"
_PICCANTE_CORE["semi di senape nera"]   = {"v": 6.0, "stato": "stimato", "base": "isotiocianato, seme nero", "nodo": "ing-semi-di-senape-nera"}
_PICCANTE_CORE["semi di senape gialla"] = {"v": 4.0, "stato": "stimato", "base": "isotiocianato, seme giallo", "nodo": "ing-semi-di-senape-gialla"}

# --- COPERTURA ALCOLICO (8o asse): ABV reale -> 0..10, derivato ---
_ANCORE_ALCOL = [(0, 0), (5, 2), (12, 4), (20, 6), (40, 8.5), (60, 10)]
_ABV_CORE = {
    "rum bianco":     {"abv": 40, "nodo": "ing-rum-bianco"},
    "rum scuro":      {"abv": 40, "nodo": "ing-rum-scuro"},
    "bourbon":        {"abv": 40, "nodo": "ing-bourbon"},
    "vodka":          {"abv": 40, "nodo": "ing-vodka"},
    "vermouth rosso": {"abv": 16, "nodo": "ing-vermouth-rosso"},
    "prosecco":       {"abv": 11, "nodo": "ing-prosecco-per-sorbetti"},
    "gin":            {"abv": 40, "nodo": None},
    "tequila":        {"abv": 38, "nodo": None},
    "whisky":         {"abv": 40, "nodo": None},
    "brandy":         {"abv": 40, "nodo": None},
    "cognac":         {"abv": 40, "nodo": None},
    "campari":        {"abv": 25, "nodo": None},
    "aperol":         {"abv": 11, "nodo": None},
    "triple sec":     {"abv": 40, "nodo": None},
    "limoncello":     {"abv": 30, "nodo": None},
}
_BILANCIA["alcolico"] = ["dolce", "acido"]

@bp.route("/v1/criteri/alcolico", methods=["GET", "POST"])
def criteri_alcolico():
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    applica = (request.args.get("conferma") or "") == "applica"
    if applica and not _admin_ok():
        return jsonify({"errore": "scrittura: non autorizzato"}), 403
    righe = []
    scritti = 0
    try:
        with connessione() as conn:
            cur = conn.cursor()
            for nome_it, info in sorted(_ABV_CORE.items()):
                val = _scala(info["abv"], _ANCORE_ALCOL)
                r = {"ingrediente": nome_it, "abv": info["abv"], "alcolico": val}
                nodo = None
                if info.get("nodo"):
                    cur.execute("SELECT id, name FROM nodes WHERE id=%s", (info["nodo"],))
                    rr = cur.fetchone()
                    if rr:
                        nodo = (rr[0], rr[1])
                if not nodo:
                    nodo = _risolvi_nodo(cur, nome_it)
                if not nodo:
                    r["stato"] = "nodo non trovato"
                    righe.append(r); continue
                r["nodo"] = nodo[0]
                if applica:
                    cur.execute("SELECT data FROM nodes WHERE id=%s", (nodo[0],))
                    row = cur.fetchone()
                    dd = row[0] if (row and isinstance(row[0], dict)) else (_json.loads(row[0]) if (row and row[0]) else {})
                    prop = dd.get("proprieta") or {}
                    meta = dd.get("proprieta_meta") or {}
                    cur_v = prop.get("alcolico")
                    if not isinstance(cur_v, (int, float)) or cur_v == 0:
                        prop["alcolico"] = val
                        meta["alcolico"] = {"stato": "derivato", "fonte": "ABV", "grezzo": f"{info['abv']}% vol"}
                        dd["proprieta"] = prop
                        dd["proprieta_meta"] = meta
                        cur.execute("UPDATE nodes SET data=%s WHERE id=%s", (_json.dumps(dd, ensure_ascii=False), nodo[0]))
                        scritti += 1
                        r["stato"] = "scritto"
                    else:
                        r["stato"] = "gia presente"
                righe.append(r)
            if applica:
                conn.commit()
            cur.close()
        return jsonify({"modo": "APPLICATO" if applica else "DRY-RUN", "scritti": scritti, "righe": righe})
    except Exception as e:
        return _errore(e)

# --- CATENA: PREPARAZIONE -> INGREDIENTE DERIVATO (vertical slice) ---
_PREPARAZIONI = {
    "prep-cordiale-al-lime": {
        "name": "Cordiale al lime (preparazione)",
        "ricetta": "ric-cls-cordiale-al-lime",
        "proprieta": {"acido": 6.0, "dolce": 6.5},
        "fonti": {
            "acido": {"stato": "stimato", "fonte": "calcolo da ricetta",
                      "base": "succo di lime pH~2.4 diluito 1:1 con acqua, bilanciato da 100g zucchero/400ml"},
            "dolce": {"stato": "stimato", "fonte": "calcolo da ricetta",
                      "base": "100 g zucchero in ~400 ml (~25%)"},
        },
        "preparazione": {
            "deriva_da_ricetta": "ric-cls-cordiale-al-lime",
            "resa": "~450 ml",
            "condizioni": "zucchero sciolto a caldo e raffreddato; succo di lime filtrato a crudo",
            "versione_processo": "v1",
            "nota_trasformazione": "profilo bilanciato, NON somma: diluizione + zucchero abbassano l'acido del lime da ~9 a ~6",
        },
    },
}

@bp.route("/v1/criteri/preparazione-derivata", methods=["GET", "POST"])
def criteri_preparazione_derivata():
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    applica = (request.args.get("conferma") or "") == "applica"
    if applica and not _admin_ok():
        return jsonify({"errore": "scrittura: non autorizzato"}), 403
    righe = []
    creati = 0
    try:
        with connessione() as conn:
            cur = conn.cursor()
            for nid, spec in sorted(_PREPARAZIONI.items()):
                r = {"nodo": nid, "name": spec["name"], "deriva_da": spec["ricetta"], "proprieta": spec["proprieta"]}
                cur.execute("SELECT 1 FROM ricette WHERE id=%s", (spec["ricetta"],))
                if not cur.fetchone():
                    r["stato"] = "ricetta d'origine non trovata"
                    righe.append(r); continue
                data = {
                    "proprieta": spec["proprieta"],
                    "proprieta_fonti": spec["fonti"],
                    "preparazione": spec["preparazione"],
                    "tipo_nodo": "preparazione",
                }
                if applica:
                    cur.execute(
                        "INSERT INTO nodes (id, name, type, data) VALUES (%s,%s,'Prodotto',%s) "
                        "ON CONFLICT (id) DO UPDATE SET name=EXCLUDED.name, data=EXCLUDED.data",
                        (nid, spec["name"], _json.dumps(data, ensure_ascii=False)))
                    creati += 1
                    r["stato"] = "creato/aggiornato"
                righe.append(r)
            if applica:
                conn.commit()
            cur.close()
        return jsonify({"modo": "APPLICATO" if applica else "DRY-RUN", "creati": creati, "righe": righe})
    except Exception as e:
        return _errore(e)

# --- FIX FENOMENI PREPARAZIONI (passo 1 revisore): oleo saccharum -> osmosi+estrazione ---
_PREP_FENOMENI = {
    "ric-cls-oleo-saccharum-classico":           [{"nome": "Osmosi", "slug": "fen-osmosi"}, {"nome": "Estrazione", "slug": "fen-estrazione"}],
    "ric-fig-oleo-saccharum-speziato":           [{"nome": "Osmosi", "slug": "fen-osmosi"}, {"nome": "Estrazione", "slug": "fen-estrazione"}],
    "ric-fig-oleo-saccharum-affumicato":         [{"nome": "Osmosi", "slug": "fen-osmosi"}, {"nome": "Estrazione", "slug": "fen-estrazione"}],
    "ric-fig-oleo-saccharum-ai-frutti-di-bosco": [{"nome": "Osmosi", "slug": "fen-osmosi"}, {"nome": "Estrazione", "slug": "fen-estrazione"}],
}

@bp.route("/v1/criteri/prep-fenomeni", methods=["GET", "POST"])
def criteri_prep_fenomeni():
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    applica = (request.args.get("conferma") or "") == "applica"
    if applica and not _admin_ok():
        return jsonify({"errore": "scrittura: non autorizzato"}), 403
    righe = []
    aggiornati = 0
    try:
        with connessione() as conn:
            cur = conn.cursor()
            for rid, fen in sorted(_PREP_FENOMENI.items()):
                cur.execute("SELECT fenomeni FROM ricette WHERE id=%s", (rid,))
                row = cur.fetchone()
                r = {"ricetta": rid}
                if not row:
                    r["stato"] = "ricetta non trovata"
                    righe.append(r); continue
                r["vecchio"] = row[0]
                r["nuovo"] = [f["nome"] for f in fen]
                if applica:
                    cur.execute("UPDATE ricette SET fenomeni=%s::jsonb WHERE id=%s",
                                (_json.dumps(fen, ensure_ascii=False), rid))
                    aggiornati += 1
                    r["stato"] = "aggiornato"
                righe.append(r)
            if applica:
                conn.commit()
            cur.close()
        return jsonify({"modo": "APPLICATO" if applica else "DRY-RUN", "aggiornati": aggiornati, "righe": righe})
    except Exception as e:
        return _errore(e)

# --- ESTENSIONE CATENA: oleo saccharum come ingrediente derivato ---
_PREPARAZIONI["prep-oleo-saccharum"] = {
    "name": "Oleo Saccharum (preparazione)",
    "ricetta": "ric-cls-oleo-saccharum-classico",
    "proprieta": {"dolce": 8.0, "aroma_fresco": 7.0},
    "fonti": {
        "dolce": {"stato": "stimato", "fonte": "calcolo da ricetta",
                  "base": "sciroppo saturo: lo zucchero scioglie negli oli/acqua estratti dalla scorza"},
        "aroma_fresco": {"stato": "stimato", "fonte": "calcolo da ricetta",
                         "base": "oli essenziali agrumati estratti dalla scorza per osmosi"},
    },
    "preparazione": {
        "deriva_da_ricetta": "ric-cls-oleo-saccharum-classico",
        "resa": "~1 parte sciroppo oleoso per scorza+zucchero",
        "condizioni": "macerazione 4-6 h; OLTRE estrae oli amari dalla parte bianca (punto critico)",
        "versione_processo": "v1",
        "nota_trasformazione": "profilo NON somma: lo zucchero NON e' piu' solo dolce, porta gli oli agrumati estratti",
        "fenomeni": [{"nome": "Osmosi", "slug": "fen-osmosi"}, {"nome": "Estrazione", "slug": "fen-estrazione"}],
    },
}

# --- resa delle preparazioni (per il costo coerente) ---
_PREPARAZIONI["prep-cordiale-al-lime"]["preparazione"]["resa_ml"] = 450
_PREPARAZIONI["prep-oleo-saccharum"]["preparazione"]["resa_ml"] = 250

# --- ESTENSIONE CATENA 2: shrub (acidulato) + vermouth infuso (alcolico) ---
_PREPARAZIONI["prep-shrub-frutti-rossi"] = {
    "name": "Shrub ai frutti rossi (preparazione)",
    "ricetta": "ric-cls-shrub-ai-frutti-rossi",
    "proprieta": {"acido": 7.0, "dolce": 6.0, "aroma_fresco": 6.0},
    "fonti": {
        "acido": {"stato": "stimato", "fonte": "calcolo da ricetta", "base": "aceto di mele (pH~3.5) + acidi dei frutti rossi"},
        "dolce": {"stato": "stimato", "fonte": "calcolo da ricetta", "base": "250 g zucchero, bilanciato dall'aceto"},
        "aroma_fresco": {"stato": "stimato", "fonte": "calcolo da ricetta", "base": "frutti rossi macerati"},
    },
    "preparazione": {
        "deriva_da_ricetta": "ric-cls-shrub-ai-frutti-rossi",
        "resa_ml": 600,
        "condizioni": "macerazione; piu' lunga = piu' estrazione aromi (punto critico)",
        "versione_processo": "v1",
        "nota_trasformazione": "profilo NON somma: l'aceto porta l'acido, la macerazione estrae gli aromi della frutta",
        "fenomeni": [{"nome": "Estrazione", "slug": "fen-estrazione"}, {"nome": "Infusione e macerazione", "slug": "fen-infusione"}],
    },
}
_PREPARAZIONI["prep-vermouth-infuso"] = {
    "name": "Vermouth Infuso (preparazione)",
    "ricetta": "ric-cls-vermouth-infuso-classico",
    "proprieta": {"alcolico": 5.0, "amaro": 5.0, "dolce": 3.0, "aroma_caldo": 4.0},
    "fonti": {
        "alcolico": {"stato": "stimato", "fonte": "vermouth tipico ~16-18% vol", "base": "ATTENZIONE: la ricetta d'origine (750ml vino + 250ml alcol neutro) darebbe ~30%, quantita alcol DA VERIFICARE"},
        "amaro": {"stato": "stimato", "fonte": "calcolo da ricetta", "base": "botaniche amare: assenzio, genziana"},
        "dolce": {"stato": "stimato", "fonte": "calcolo da ricetta", "base": "100 g zucchero"},
        "aroma_caldo": {"stato": "stimato", "fonte": "calcolo da ricetta", "base": "erbe aromatiche infuse"},
    },
    "preparazione": {
        "deriva_da_ricetta": "ric-cls-vermouth-infuso-classico",
        "resa_ml": 1100,
        "condizioni": "infusione; tempo cruciale per sviluppare gli aromi (punto critico)",
        "versione_processo": "v1",
        "nota_trasformazione": "profilo NON somma: le botaniche portano amaro e aroma; l'alcol fortifica il vino",
        "fenomeni": [{"nome": "Infusione e macerazione", "slug": "fen-infusione"}],
    },
}

# --- ESTENSIONE CATENA 3: oleo affumicato (aroma caldo) + vermouth speziato ---
_PREPARAZIONI["prep-oleo-saccharum-affumicato"] = {
    "name": "Oleo Saccharum Affumicato (preparazione)",
    "ricetta": "ric-fig-oleo-saccharum-affumicato",
    "proprieta": {"dolce": 8.0, "aroma_caldo": 6.0, "aroma_fresco": 5.0},
    "fonti": {
        "dolce": {"stato": "stimato", "fonte": "calcolo da ricetta", "base": "150 g zucchero saturo di oli estratti"},
        "aroma_caldo": {"stato": "stimato", "fonte": "calcolo da ricetta", "base": "affumicatura (hickory/melo), <60C per non bruciare gli oli (punto critico)"},
        "aroma_fresco": {"stato": "stimato", "fonte": "calcolo da ricetta", "base": "oli agrumati di limone e lime"},
    },
    "preparazione": {
        "deriva_da_ricetta": "ric-fig-oleo-saccharum-affumicato",
        "resa_ml": 200,
        "condizioni": "osmosi scorze+zucchero; affumicatura a freddo <60C",
        "versione_processo": "v1",
        "nota_trasformazione": "profilo NON somma: l'affumicatura aggiunge aroma caldo che gli ingredienti crudi non hanno",
        "fenomeni": [{"nome": "Osmosi", "slug": "fen-osmosi"}, {"nome": "Estrazione", "slug": "fen-estrazione"}],
    },
}
_PREPARAZIONI["prep-vermouth-speziato"] = {
    "name": "Vermouth Infuso Speziato (preparazione)",
    "ricetta": "ric-fig-vermouth-infuso-speziato",
    "proprieta": {"alcolico": 4.0, "aroma_caldo": 6.0, "amaro": 4.0, "dolce": 3.0},
    "fonti": {
        "alcolico": {"stato": "stimato", "fonte": "calcolo da ricetta", "base": "vermouth rosso ~16% diluito con 200ml acqua -> ~12-13%"},
        "aroma_caldo": {"stato": "stimato", "fonte": "calcolo da ricetta", "base": "cannella, chiodi di garofano, cardamomo infusi"},
        "amaro": {"stato": "stimato", "fonte": "calcolo da ricetta", "base": "base vermouth (botaniche)"},
        "dolce": {"stato": "stimato", "fonte": "calcolo da ricetta", "base": "50 g zucchero"},
    },
    "preparazione": {
        "deriva_da_ricetta": "ric-fig-vermouth-infuso-speziato",
        "resa_ml": 950,
        "condizioni": "infusione <50-55C per non estrarre amari dalle spezie (punto critico)",
        "versione_processo": "v1",
        "nota_trasformazione": "profilo NON somma: le spezie portano aroma caldo; l'acqua abbassa l'alcol del vermouth base",
        "fenomeni": [{"nome": "Infusione e macerazione", "slug": "fen-infusione"}],
    },
}

# --- COPERTURA GUSTO 3: peperone (pin al nodo usato) + capperi (acido da pH) ---
_USDA_NODO_FISSO.update({
    "peperone": "ing-base-peperone",
    "capperi": "ing-capperi",
})
_PH_CORE.update({
    "capperi": 3.4,
})

# --- VETRINA: la preparazione come ingrediente derivato (sola lettura) ---
# Serve la card che /app2 mostra quando apri una preparazione: cosa diventa
# (profilo trasformato + stato di OGNI valore), resa, condizioni, fenomeni,
# e il rimando alla ricetta d'origine per il costo. Nessun numero inventato:
# valori e stato vengono dal nodo; il costo lo fa il food-cost della ricetta.
@bp.route("/v1/preparazione/<nid>", methods=["GET"])
def preparazione_card(nid):
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("SELECT name, data FROM nodes WHERE id=%s", (nid,))
            row = cur.fetchone()
            if not row:
                cur.close()
                return jsonify({"errore": "preparazione non trovata", "id": nid}), 404
            nome, data = row[0], row[1]
            dd = data if isinstance(data, dict) else (_json.loads(data) if data else {})
            if dd.get("tipo_nodo") != "preparazione" and not nid.startswith("prep-"):
                cur.close()
                return jsonify({"errore": "il nodo non e' una preparazione", "id": nid}), 400
            prop = dd.get("proprieta") or {}
            fonti = dd.get("proprieta_fonti") or {}
            prep = dd.get("preparazione") or {}
            rid = prep.get("deriva_da_ricetta")

            # profilo: ogni asse col suo valore e il suo STATO (stimato/corretto/verificato)
            profilo = []
            for asse, val in sorted(prop.items(),
                                    key=lambda kv: -(kv[1] if isinstance(kv[1], (int, float)) else 0)):
                f = fonti.get(asse) or {}
                profilo.append({
                    "asse": asse,
                    "valore": val,
                    "stato": f.get("stato", "stimato"),
                    "perche": f.get("base") or f.get("fonte") or "",
                })

            # fenomeni: prima dal blocco preparazione, poi dalla mappa oleo, poi dalla ricetta
            fenomeni = prep.get("fenomeni") or _PREP_FENOMENI.get(rid) or []

            ricetta = {}
            if rid:
                cur.execute("SELECT nome, descrizione, ingredienti, fenomeni, punto_critico, porzioni "
                            "FROM ricette WHERE id=%s", (rid,))
                rr = cur.fetchone()
                if rr:
                    ing = rr[2] if isinstance(rr[2], list) else (_json.loads(rr[2]) if rr[2] else [])
                    fen_ric = rr[3] if isinstance(rr[3], list) else (_json.loads(rr[3]) if rr[3] else [])
                    if not fenomeni:
                        fenomeni = fen_ric
                    ricetta = {
                        "id": rid,
                        "nome": rr[0],
                        "descrizione": rr[1] or "",
                        "ingredienti": ing,
                        "punto_critico": rr[4] or "",
                        "porzioni": rr[5] or "",
                    }
            cur.close()

        return jsonify({
            "id": nid,
            "nome": nome,
            "tipo": "preparazione",
            "deriva_da_ricetta": rid,
            "ricetta": ricetta,
            "resa_ml": prep.get("resa_ml"),
            "resa": prep.get("resa", ""),
            "condizioni": prep.get("condizioni", ""),
            "versione_processo": prep.get("versione_processo", ""),
            "cosa_diventa": prep.get("nota_trasformazione", ""),
            "profilo": profilo,
            "fenomeni": fenomeni,
            "costo": {
                "deriva_da_ricetta": rid,
                "resa_ml": prep.get("resa_ml"),
                "food_cost_endpoint": ("/v1/ricetta/%s/food-cost" % rid) if rid else None,
                "nota": "EUR/L = costo totale ingredienti della ricetta / resa in litri",
            },
        })
    except Exception as e:
        return _errore(e)


# --- DIAGNOSTICO (sola lettura): ingredienti USATI senza prezzo proprio ---
@bp.route("/v1/criteri/prezzi-da-fare", methods=["GET"])
def criteri_prezzi_da_fare():
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    import json as _json
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("""
                SELECT n.id, n.name, COUNT(e.from_id) AS usi
                FROM nodes n
                JOIN edges e ON e.to_id = n.id AND e.relation = 'usa_reagente'
                WHERE n.type IN ('Ingrediente','Prodotto')
                GROUP BY n.id, n.name
                ORDER BY usi DESC
            """)
            usati = cur.fetchall()
            da_fare = []
            con = 0
            for rid, nome, usi in usati:
                cur.execute("SELECT data FROM nodes WHERE id=%s", (rid,))
                row = cur.fetchone()
                dd = row[0] if (row and isinstance(row[0], dict)) else (_json.loads(row[0]) if (row and row[0]) else {})
                pk = dd.get("prezzo_kg")
                if isinstance(pk, (int, float)) and pk > 0:
                    con += 1
                else:
                    da_fare.append({"nodo": rid, "nome": nome, "usato_in": usi})
            cur.close()
        return jsonify({"usati_totali": len(usati), "con_prezzo": con, "senza_prezzo": len(da_fare),
                        "da_fare": da_fare[:60],
                        "nota": "Usati senza prezzo_kg sul nodo (il food cost ripiega su ISMEA, ma il prezzo proprio e' meglio)."})
    except Exception as e:
        return _errore(e)

# --- DIAG DEPLOY (sola lettura): schema reale tabella ricette + versioni pacchetti installati ---
@bp.route("/v1/criteri/diag-deploy", methods=["GET"])
def criteri_diag_deploy():
    if not DATABASE_URL:
        return jsonify({"nota": "DB non disponibile"})
    out = {}
    try:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute("""SELECT column_name, data_type, is_nullable, column_default
                           FROM information_schema.columns WHERE table_name='ricette'
                           ORDER BY ordinal_position""")
            out["ricette_colonne"] = [{"nome": r[0], "tipo": r[1], "null": r[2], "default": r[3]} for r in cur.fetchall()]
            cur.execute("SELECT indexdef FROM pg_indexes WHERE tablename='ricette'")
            out["ricette_indici"] = [r[0] for r in cur.fetchall()]
            cur.close()
    except Exception as e:
        out["ricette_errore"] = _testo_errore(e)
    try:
        import importlib.metadata as _md
        pkgs = ["flask", "gunicorn", "psycopg2-binary", "qrcode", "sentry-sdk", "reportlab", "cloudinary", "openai", "anthropic", "requests", "Pillow"]
        out["versioni"] = {}
        for p in pkgs:
            try:
                out["versioni"][p] = _md.version(p)
            except Exception:
                out["versioni"][p] = "(non installato)"
    except Exception as e:
        out["versioni_errore"] = _testo_errore(e)
    return jsonify(out)