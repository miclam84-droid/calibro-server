# ============================================================
# NUTRIZIONALE — valori nutrizionali + allergeni per ingrediente.
# ONESTÀ: mostra SOLO ciò che è realmente sul nodo. Il grafo NON contiene
# un pannello nutrizionale USDA grezzo completo: gli UNICI numeri misurati
# persistiti sul nodo sono i `grezzo` dentro proprieta_meta, scritti dalle
# pipeline di derivazione del gusto (USDA / CIQUAL / glutammato), e SOLO per
# gli assi derivati. Ognuno porta la sua `fonte`. Niente numeri senza fonte.
# Gli allergeni NON sono memorizzati sul nodo: si deducono in modo
# DETERMINISTICO dal nome (Reg. UE 1169/2011), riusando routes/allergeni.py.
# Dove un dato non c'è: "—" / null, mai inventato. Sola lettura.
# ============================================================
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import os
import json

from flask import Blueprint, jsonify, render_template

bp_nutri = Blueprint("nutrizionale", __name__)

# Mappa asse-gusto -> campo nutrizionale misurato + unità.
# Il `grezzo` di questi assi è l'unica misura compositiva reale persistita
# sul nodo (vedi routes/deriva_gusti.py, deriva_gusti_ciqual.py, deriva_umami.py).
CAMPI_NUTRI = [
    ("dolce",  "Zuccheri",          "g/100g"),
    ("salato", "Sodio",             "mg/100g"),
    ("grasso", "Grassi",            "g/100g"),
    ("acido",  "Acidi organici",    "g/100g"),
    ("umami",  "Glutammato libero", "mg/100g"),
]


def estrai_valori(data):
    """Funzione PURA (nessun DB): dal `data` JSONB del nodo estrae i valori
    nutrizionali realmente presenti. Ogni voce esce SEMPRE (così il pannello
    dichiara anche ciò che manca con "—"), ma `valore`/`unita`/`fonte` sono
    valorizzati SOLO se c'è un grezzo misurato con una fonte citata.
    Un numero senza fonte NON viene mai esposto: diventa null."""
    dd = data if isinstance(data, dict) else (json.loads(data) if data else {})
    meta = dd.get("proprieta_meta", {}) or {}
    valori = []
    for asse, campo, unita in CAMPI_NUTRI:
        m = (meta.get(asse) or {}) if isinstance(meta.get(asse), dict) else {}
        grezzo = m.get("grezzo")
        # Il motore umami EUC salva `grezzo` come dict ricco (glutammato + nucleotidi
        # + provenienza + EUC). Il pannello mostra il glutammato libero (mg/100g), che
        # e' il numero della colonna: estrailo. Gli altri assi hanno grezzo scalare.
        if isinstance(grezzo, dict):
            grezzo = grezzo.get("glutammato_mg")
        fonte = m.get("fonte")
        # presente solo se abbiamo SIA un numero misurato SIA la sua provenienza
        presente = (grezzo is not None) and bool(fonte)
        valori.append({
            "campo": campo,
            "asse": asse,
            "valore": grezzo if presente else None,
            "unita": unita if presente else None,
            "fonte": fonte if presente else None,
            "stato": m.get("stato") if presente else None,
        })
    return valori


# Pannello nutrizionale completo (se persistito dalla pipeline USDA, campo `nutrienti`).
# Ordine e etichette da etichetta alimentare (Reg. UE 1169/2011).
PANNELLO_ETICHETTE = [
    ("energia_kcal",  "Energia"),
    ("grassi",        "Grassi"),
    ("grassi_saturi", "di cui acidi grassi saturi"),
    ("carboidrati",   "Carboidrati"),
    ("zuccheri",      "di cui zuccheri"),
    ("fibre",         "Fibre"),
    ("proteine",      "Proteine"),
    ("sodio",         "Sodio"),
]


def estrai_pannello(data):
    """Funzione PURA: dal `data` del nodo estrae il pannello nutrizionale completo
    (campo `nutrienti`, scritto dalla pipeline USDA con la sua fonte). Lista vuota
    se il nodo non ha il pannello: nessun valore inventato."""
    dd = data if isinstance(data, dict) else (json.loads(data) if data else {})
    nutr = dd.get("nutrienti") or {}
    if not isinstance(nutr, dict) or not nutr:
        return [], None
    meta = dd.get("nutrienti_meta", {}) or {}
    fonte = meta.get("fonte")
    righe = []
    for chiave, etichetta in PANNELLO_ETICHETTE:
        v = nutr.get(chiave)
        if isinstance(v, dict) and v.get("valore") is not None and fonte:
            righe.append({"campo": etichetta, "chiave": chiave,
                          "valore": v.get("valore"), "unita": v.get("unita"), "fonte": fonte})
    return righe, fonte


def _deduci_allergeni_da_nome(nome):
    """Allergeni dedotti dal NOME dell'ingrediente (non memorizzati sul nodo).
    Deterministico, Reg. UE 1169/2011. Riusa la logica legale di routes/allergeni.py."""
    try:
        from routes.allergeni import deduci_allergeni, ALLERGENI_UE
    except Exception:
        return []
    ids, _warning = deduci_allergeni([nome], nome_piatto="")
    _map = {a["id"]: a for a in ALLERGENI_UE}
    return [{"id": i, "nome": _map[i]["it"], "icona": _map[i]["icona"]}
            for i in ids if i in _map]


# Revisore 19/12 sera: la scheda mostra solo gli allergeni CERTI dedotti dal nome; va detto che
# non è una verifica completa (possibili e prodotti di marca non compaiono). Le pagine
# (scheda-nuovo.html, nutrizione.html) mostrano lo stesso testo in it/en/es.
AVVERTENZA_ALLERGENI = ("Qui compaiono solo gli allergeni certi dedotti dal nome: non è una "
                        "verifica completa dell'assenza di allergeni. Controllare sempre "
                        "l'etichetta del prodotto usato.")

_NOTA = ("Pannello onesto: i valori nutrizionali mostrati sono gli UNICI "
         "realmente misurati e persistiti sul nodo (il `grezzo` compositivo "
         "degli assi derivati, con la sua fonte). Il grafo non contiene un "
         "pannello USDA completo (energia, proteine, carboidrati, fibre): dove "
         "non c'è un dato si legge “—”, non si inventa uno zero. Gli "
         "allergeni sono dedotti in modo deterministico dal nome "
         "(Reg. UE 1169/2011), non sono un campo del nodo: il professionista "
         "verifica e conferma.")

_NOTA_PANNELLO = ("Pannello nutrizionale derivato da USDA FoodData Central (dominio "
                  "pubblico), per 100 g di prodotto, con la fonte citata. I valori "
                  "compositivi degli assi del gusto restano elencati a parte. Gli "
                  "allergeni sono dedotti in modo deterministico dal nome "
                  "(Reg. UE 1169/2011), non sono un campo del nodo: il professionista "
                  "verifica e conferma. Dove un dato non c'è si legge “—”, non si "
                  "inventa uno zero.")


def costruisci_scheda(nome_reale, data):
    """Compone il payload completo da nome + data del nodo. Pura, testabile."""
    valori = estrai_valori(data)
    pannello, fonte_pannello = estrai_pannello(data)
    allergeni = _deduci_allergeni_da_nome(nome_reale)
    nota = _NOTA_PANNELLO if pannello else _NOTA
    return {
        "trovato": True,
        "nome": nome_reale,
        "pannello": pannello,          # pannello nutrizionale completo (se presente)
        "fonte_pannello": fonte_pannello,
        "valori": valori,              # grezzi compositivi degli assi del gusto
        "allergeni": allergeni,
        "avvertenza_allergeni": AVVERTENZA_ALLERGENI,
        "note_onesta": nota,
    }


def _cerca_nodo(nome):
    """Legge il nodo da Postgres (sola lettura). Ritorna (nome_reale, data) o None."""
    import psycopg2
    dburl = os.environ.get("DATABASE_URL")
    if not dburl:
        return None, "no db"
    conn = None
    try:
        conn = psycopg2.connect(dburl)
        cur = conn.cursor()
        cur.execute("""SELECT name, data FROM nodes
                       WHERE type IN ('Ingrediente','Prodotto') AND LOWER(name) LIKE LOWER(%s)
                       ORDER BY LENGTH(name) LIMIT 1""", (f"%{nome}%",))
        row = cur.fetchone()
        cur.close(); conn.close()
        if not row:
            return None, None
        return (row[0], row[1]), None
    except Exception as e:
        try:
            if conn:
                conn.close()
        except Exception:
            pass
        return None, _testo_errore(e)


@bp_nutri.route("/v1/nutrizionale/<path:nome>", methods=["GET"])
def nutrizionale_json(nome):
    """JSON: {nome, valori:[{campo, valore, unita, fonte}], allergeni:[...], note_onesta}.
    Ogni valore porta la sua fonte da proprieta_meta. Niente numeri senza fonte."""
    esito, errore = _cerca_nodo(nome)
    if errore == "no db":
        return jsonify({"errore": "no db"}), 400
    if errore:
        return jsonify({"errore": errore}), 500
    if esito is None:
        return jsonify({"trovato": False, "nome_cercato": nome,
                        "valori": [], "allergeni": [],
                        "avvertenza_allergeni": AVVERTENZA_ALLERGENI, "note_onesta": _NOTA})
    nome_reale, data = esito
    return jsonify(costruisci_scheda(nome_reale, data))


@bp_nutri.route("/nutrizione/", defaults={"nome": ""})
@bp_nutri.route("/nutrizione/<path:nome>")
def nutrizione_page(nome):
    """Pagina isolata (riusa matter2.css) che rende il JSON in modo leggibile."""
    return render_template("nutrizione.html", nome=nome)
