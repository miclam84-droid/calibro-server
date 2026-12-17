"""Verifica della selezione del fenomeno a due responsabilità (Q1, approvata dal revisore il 17/12/2026).

SOLO STRUMENTO DI VERIFICA: non è usato dalla chat pubblica e non cambia la logica di produzione.
1. Le parole chiave (regole P1', confronto a inizio parola) generano fino a 8 CANDIDATI.
2. Il modello sceglie uno dei candidati oppure «nessuno» (elenco chiuso; non può proporre fonti).
3. Un CONTROLLO FINALE indipendente dalla scelta decide se la scheda è mostrabile:
   il fenomeno deve avere un indizio su alias o nome nella domanda e non essere di un altro settore.
4. Il CONTESTO per il modello (livello 1) è separato: candidati orientativi, mai fonti.
La fonte viene letta dal sistema solo dopo il controllo finale.
Nessuna scrittura nel database: la chiamata al modello non passa dal registro costi del gateway.
"""
import hashlib
import json
import os
import re
import urllib.request

from retrieval import normalizza, _ngrams

MODELLO = "claude-haiku-5-5"
K_CANDIDATI = 8
K_CONTESTO = 3

STOP = set("""il lo la i gli le l un uno una un' di da del dello della dei degli delle dell dal dallo dalla dai dagli dalle dall
a al allo alla ai agli alle all in nel nello nella nei negli nelle nell su sul sullo sulla sui sugli sulle sull con col coi per tra fra
e ed o od ma se che chi cui non né ne più meno molto molta molti molte poco poca pochi poche troppo troppa troppi troppe tanto
come quando quanto quanta quanti quante perché perche dove cosa cos qual quale quali
mio mia miei mie tuo tua tuoi tue suo sua suoi sue nostro nostra vostro vostra loro questo questa questi queste quello quella quelli quelle
è e' sono sei siamo siete ho hai ha abbiamo avete hanno essere avere fare faccio fai fa fanno viene vengono vengo diventa diventano esce escono
posso puoi può possiamo devo deve devono modo tutta tutto tutti tutte sempre spesso invece poi prima dopo anche già ancora solo cambia cambiano
succede succedono cause causa sbaglio sbaglia correggo correggere lo mi ti si ci vi me te se c d quell bell sull nell all
uso usa usare metto mette mettere fammi dimmi scrivimi voglio vorrei serve servono aiuta aiutano funziona funzionano
volta volte giorno giorni ora ore minuti secondi gradi grado cosa problema mentre ieri oggi domani notte sera mattina""".split())
GENERICI = set("""zucchero sale farina acqua burro olio latte panna uovo uova albume tuorlo lievito ghiaccio frigo freezer forno
pane impasto carne pesce vino birra caffè caffe cioccolato succo sciroppo riso pasta""".split())
GEN_NOME = {"impasto", "pane", "acqua", "forno", "cottura", "lievito"} | GENERICI
GEN_TESTO = {"impasto", "pane", "acqua", "forno", "cottura", "lievito", "struttura", "calore"}
SPIE = {
    "panificazione": ["impasto", "farina", "lievito", "lievitazione", "mollica", "crosta", "glutine", "maglia", "brioche", "pane", "pizza",
                      "manitoba", "idratazione", "forno", "biga", "poolish", "autolisi", "focaccia", "ciabatta", "panettone", "alveolatura",
                      "alveoli", "raffermo", "teglia", "croissant", "cornetto", "sfoglia", "laminazione"],
    "bar": ["cocktail", "drink", "gin", "vodka", "rum", "tequila", "whisky", "negroni", "amaro", "bitter", "vermouth", "shakerato", "mescolato",
            "diluizione", "ghiaccio", "infusione", "fat washing", "fat-washing", "chiarificazione", "garnish", "citrico", "sciroppo", "lime",
            "limone", "cordiale", "sour", "spritz", "tonic", "tonica", "soda", "prosecco", "aperol", "shaker", "dry shake", "gradazione"],
    "caffetteria": ["caffè", "caffe", "espresso", "estrazione", "macinatura", "tostatura", "chicco", "barista"],
    "pasticceria": ["pasticcera", "meringa", "ganache", "cioccolato", "temperaggio", "glassa", "pan di spagna", "zabaione", "caramello",
                    "biscotti", "frolla", "crema pasticcera", "choux", "mousse"],
    "gelateria": ["gelato", "sorbetto", "overrun", "mantecazione", "crioscopia", "stabilizzante"],
    "cucina": ["carne", "rosolatura", "brasato", "sottovuoto", "emulsione", "salsa", "soffritto", "maillard", "maionese", "olandese",
               "risotto", "anatra", "petto", "pollo", "manzo", "umido", "brodo", "carbonara", "guanciale", "fagiolini", "patatine", "frittura",
               "sous vide", "riposare"],
    "vino": ["vino", "tannini", "affinamento", "botte", "polifenoli", "solfiti", "macerazione"],
    "birra": ["birra", "luppolo", "mosto", "ammostamento"],
}
DISCIPLINE = set(SPIE)
PESI = {"a_multi": 200, "a_spec": 150, "a_gen": 40, "n_exact": 120, "n_multi": 60, "n_spec": 45, "n_gen": 8,
        "t_multi": 25, "t_single": 12, "settore": 20}

PROMPT = """Sei il classificatore di Matter, uno strumento scientifico per professionisti di bar, forno, pasticceria e cucina.
Domanda del professionista:
«{domanda}»

Candidati (fenomeni del grafo di Matter trovati per parole chiave; possono essere tutti sbagliati):
{elenco}

Scegli il SOLO candidato il cui meccanismo spiega direttamente il problema o la domanda.
Se nessuno spiega direttamente la domanda, oppure la domanda non riguarda un fenomeno fisico o chimico (costi, orari, testi, marketing), rispondi «nessuno».
Non inventare fenomeni né fonti. Usa solo gli id dell'elenco.
Rispondi SOLO con JSON: {{"scelta": "<id dell'elenco oppure nessuno>", "motivo": "<massimo 25 parole>"}}"""

CONFIG = {"modello": MODELLO, "k_candidati": K_CANDIDATI, "k_contesto": K_CONTESTO, "pesi": PESI,
          "temperatura": "non inviata: il modello 5.5 non accetta il parametro",
          "regole_sha256": hashlib.sha256(json.dumps([sorted(STOP), sorted(GENERICI), sorted(GEN_TESTO), SPIE, PESI],
                                                     ensure_ascii=False, sort_keys=True).encode()).hexdigest(),
          "prompt_sha256": hashlib.sha256(PROMPT.encode()).hexdigest()}


def dominio(domanda):
    d = normalizza(domanda)
    p = {}
    for dom, spie in SPIE.items():
        c = sum(1 for s in spie if re.search(r"\b" + re.escape(s) + r"\b", d))
        if c:
            p[dom] = c
    return max(p, key=p.get) if p else ""


def forme(domanda):
    t = normalizza(domanda).split()
    out = []
    for n in (3, 2):
        for g in _ngrams(t, n):
            w = g.split()
            if w[0] in STOP or w[-1] in STOP:
                continue
            out.append(g)
    for w in t:
        if w in STOP or len(w) < 3:
            continue
        out.append(w)
    return out


def _pat(f):
    if " " in f or len(f) >= 5:
        return r"(?<![\w])" + re.escape(f)                     # inizio parola
    return r"(?<![\w])" + re.escape(f) + r"(?![\w])"          # parola intera


def carica_fenomeni(conn):
    """Legge i fenomeni in SOLA LETTURA (la connessione è aperta read-only dal chiamante)."""
    cur = conn.cursor()
    cur.execute("SELECT id, name, domain, data FROM nodes WHERE type = 'Fenomeno' ORDER BY id")
    out = []
    for nid, name, dom, data in cur.fetchall():
        d = data if isinstance(data, dict) else json.loads(data or "{}")
        scheda = d.get("scheda") or {}
        testo_it = scheda.get("it") if isinstance(scheda, dict) else (scheda if isinstance(scheda, str) else "")
        prima = re.split(r"(?<=[.!?])\s", (testo_it or "").strip(), maxsplit=1)[0][:200]
        cf = d.get("causalita_fonte") or {}
        fonti = cf.get("fonti") if isinstance(cf, dict) else None
        out.append({"id": nid, "nome": name, "nn": normalizza(name), "dom": (dom or "").lower(),
                    "tx": json.dumps(d, ensure_ascii=False).lower(),
                    "al": [normalizza(a) for a in (d.get("aliases") or []) if normalizza(str(a))],
                    "prima_riga": prima,
                    "fonte": (fonti[0].get("titolo") if fonti and isinstance(fonti[0], dict) else None)})
    cur.close()
    return out


def indizi(fen, domanda):
    dq = dominio(domanda)
    F = forme(domanda)
    out = {}
    for f in fen:
        k = dict(a_multi=0, a_spec=0, a_gen=0, n_exact=0, n_multi=0, n_spec=0, n_gen=0, t_multi=0, t_single=0)
        for fo in F:
            multi = " " in fo
            if fo in f["al"]:
                k["a_multi" if multi else ("a_gen" if fo in GENERICI else "a_spec")] += 1
            if multi or len(fo) >= 4:
                if f["nn"] == fo:
                    k["n_exact"] += 1
                elif re.search(_pat(fo), f["nn"]):
                    k["n_multi" if multi else ("n_gen" if fo in GEN_NOME else "n_spec")] += 1
            if (multi or len(fo) >= 5) and fo not in GEN_TESTO and re.search(_pat(fo), f["tx"]):
                k["t_multi" if multi else "t_single"] += 1
        if any(k.values()):
            k["settore"] = 1 if dq and f["dom"] == dq else (-1 if dq and f["dom"] in DISCIPLINE else 0)
            k["punteggio"] = sum(PESI[x] * k[x] for x in PESI)
            out[f["id"]] = k
    return dq, out


def candidati(fen, domanda, k=K_CANDIDATI):
    """Fino a k candidati con almeno un indizio: possono essere meno di k, anche zero."""
    dq, ind = indizi(fen, domanda)
    per_id = {f["id"]: f for f in fen}
    ordinati = sorted(ind.items(), key=lambda kv: (-kv[1]["punteggio"], kv[0]))[:k]
    return dq, [{"id": i, "nome": per_id[i]["nome"], "prima_riga": per_id[i]["prima_riga"], "indizi": v} for i, v in ordinati]


def _chiama_modello(prompt, timeout=40):
    """Chiamata diretta all'API, SENZA registro su database (vincolo dello strumento di verifica)."""
    key = os.environ.get("ANTHROPIC_API_KEY")
    if not key:
        raise ValueError("ANTHROPIC_API_KEY non configurata")
    body = json.dumps({"model": MODELLO, "max_tokens": 200,
                       "messages": [{"role": "user", "content": prompt}]}).encode("utf-8")
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, method="POST",
                                 headers={"x-api-key": key, "anthropic-version": "2023-06-01",
                                          "Content-Type": "application/json"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        data = json.loads(r.read().decode("utf-8"))
    return "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text")


def scelta_modello(domanda, cands, chiama=None):
    chiama = chiama or _chiama_modello
    if not cands:
        return {"scelta": "nessuno", "motivo": "nessun candidato con indizi", "grezzo": "", "fuori_elenco": False}
    elenco = "\n".join(f"- {c['id']} — {c['nome']}: {c['prima_riga']}" for c in cands)
    grezzo = chiama(PROMPT.format(domanda=domanda, elenco=elenco)) or ""
    m = re.search(r"\{.*\}", grezzo, re.DOTALL)
    try:
        js = json.loads(m.group(0)) if m else {}
    except Exception:
        js = {}
    s = str(js.get("scelta", "nessuno")).strip()
    ids = {c["id"] for c in cands}
    fuori = s not in ids and s.lower() != "nessuno"
    return {"scelta": s if s in ids else "nessuno", "motivo": str(js.get("motivo", ""))[:300],
            "grezzo": grezzo[:500], "fuori_elenco": fuori}


def controllo_finale(scelta, ind):
    """Indipendente dalla scelta del modello: indizio su alias o nome nella domanda, settore non in conflitto."""
    if scelta == "nessuno":
        return False, "il modello ha scelto nessuno"
    k = ind.get(scelta)
    if not k:
        return False, "il fenomeno scelto non ha indizi nella domanda"
    if sum(k[x] for x in ("a_multi", "a_spec", "a_gen", "n_exact", "n_multi", "n_spec", "n_gen")) == 0:
        return False, "solo indizi nel testo della scheda, nessuno su alias o nome"
    if k["settore"] == -1:
        return False, "fenomeno di un altro settore"
    return True, "superato"


def contesto(cands, k=K_CONTESTO):
    """Livello 1: candidati orientativi per il ragionamento del modello, mai presentati come fonti."""
    return [c["id"] for c in cands if c["indizi"]["settore"] != -1][:k]


def verifica_domanda(fen, domanda, chiama=None):
    dq, cands = candidati(fen, domanda)
    sc = scelta_modello(domanda, cands, chiama)
    _, ind = indizi(fen, domanda)
    ok, motivo = controllo_finale(sc["scelta"], ind)
    decisione = sc["scelta"] if ok else "NESSUNA"
    fonte = next((f["fonte"] for f in fen if f["id"] == decisione), None) if ok else None
    return {"settore_domanda": dq, "candidati": cands, "modello": sc, "controllo": motivo,
            "decisione": decisione, "fonte": fonte, "contesto": contesto(cands)}
