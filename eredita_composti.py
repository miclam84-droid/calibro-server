# ============================================================
# eredita_composti.py — regole per l'ereditarieta' dei composti aromatici
# (lotto 14, verdetto del revisore 25/12/2026).
#
# Cosa era successo: dieci rotte di routes/admin_migrazioni.py (piu' /admin/eredita-composti-v2)
# copiavano TUTTI gli archi contiene_composto da un "genitore" scelto per SOTTOSTRINGA del nome
# (LIKE '%mela%') e preso come il nodo piu' ricco o il primo che capita (LIMIT 1): cosi'
# "melanzana" ha ricevuto i composti della mela, "burro chiarificato" quelli del cacao, 22 aceti
# quelli del lampone. L'arco copiato non diceva da dove veniva.
#
# Regole approvate dal revisore (25/12), qui come guardie:
#   1. il genitore si indica con ID ESPLICITO o con NOME ESATTO (nodo unico); mai sottostringa,
#      mai "il piu' ricco", mai LIMIT 1 su un LIKE;
#   2. ogni arco ereditato registra l'origine: data.origine = "ereditato:<id del genitore>";
#   3. un nodo con data.composti_stato = 'non_disponibile' (svuotato da una bonifica) non
#      riceve composti da nessun percorso automatico.
#
# eredita_composti() e' l'UNICO punto da cui una futura eredita' potra' passare. Oggi NESSUNA
# rotta lo usa (tests/test_eredita_composti_bloccata.py lo verifica): resta spento finche' il
# revisore non approva un uso preciso.
# ============================================================
import hashlib
import json
import logging
import re
from decimal import Decimal

STATO_NON_DISPONIBILE = "non_disponibile"
PREFISSO_ORIGINE = "ereditato:"
CODICE_ROTTA_DISATTIVATA = "EREDITA_COMPOSTI_DISATTIVATA"

# Tipi ammessi (correzione 1 del revisore 26/12: stessa regola per id e per nome).
# GENITORE: Ingrediente o Prodotto. Sono i due tipi che nel grafo portano archi contiene_composto
#   propri: i nodi ahn_ del seed (grafo/seed-ahn-ingredienti.sql li crea come 'Prodotto'), gli
#   usda_ ('Prodotto', app.py import-usda), gli ing-/ai_ ('Ingrediente'); ed e' la coppia che
#   tutto il codice usa per dire "materia prima" (type IN ('Ingrediente','Prodotto')).
# FIGLIO: solo Ingrediente. Le varianti che l'eredita' riguarda (aceto di X, latte intero, ...)
#   sono gli ing-/ai_ che importa_composti.py e aggiungi_ingrediente.py creano come 'Ingrediente'.
#   'Prodotto' resta fuori perche' contiene anche preparazioni (grafo/seed-agganci-sicurezza.sql:
#   'Impasto in frigo', 'Preparazione con uova crude'): copiare su una preparazione i composti di
#   un solo genitore sarebbe un dato falso. Composto, Fenomeno, Tecnica, Ricetta, ecc.: mai.
TIPI_GENITORE = ("Ingrediente", "Prodotto")
TIPI_FIGLIO = ("Ingrediente",)
_log = logging.getLogger(__name__)

# Le rotte spente (prerequisito della bonifica 14a). Righe del codice originale in origin/master
# aa25662, routes/admin_migrazioni.py: il codice resta nella storia git.
ROTTE_DISATTIVATE = {
    "/admin/collega-varianti-genitore": (
        3598, "parola-madre trovata come sottostringa del nome ('mela' dentro 'melanzana'), poi "
              "copiati i composti del nodo PIU' RICCO il cui nome contiene quella parola "
              "(LIKE '%…%' ORDER BY numero di composti DESC LIMIT 1)"),
    "/admin/aggiungi-tagli-carne": (
        3708, "genitore = il nodo piu' ricco con 'manzo' nel nome (LIKE '%manzo%' … LIMIT 1)"),
    "/admin/aggiungi-varieta-pomodoro": (
        3768, "genitore = il nodo piu' ricco con 'pomodoro' nel nome (LIKE '%pomodoro%' … LIMIT 1)"),
    "/admin/aggiungi-varieta-farina": (
        3822, "genitore = il nodo piu' ricco con 'farina' nel nome (LIKE '%farina%' … LIMIT 1)"),
    "/admin/aggiungi-formaggi-pesce": (
        3880, "genitore ahn_ = il primo che capita con la parola nel nome (LIKE '%x%' LIMIT 1, "
              "senza ORDER BY)"),
    "/admin/collega-composti-esteso": (
        3986, "dizionario IT->EN per sottostringa ('peperon' dentro 'peperoncino' -> bell_pepper), "
              "poi il nodo ahn_ piu' ricco con LIKE '%…%' LIMIT 1"),
    "/admin/aggiungi-verdure-erbe": (
        4052, "genitore ahn_ = il primo che capita (LIKE '%x%' LIMIT 1, senza ORDER BY)"),
    "/admin/aggiungi-frutta-salumi": (
        4120, "genitore ahn_ = il primo che capita (LIKE '%x%' LIMIT 1): 'apple' -> apple brandy "
              "per la Mela Annurca"),
    "/admin/aggiungi-legumi-dispensa": (
        4186, "genitore ahn_ = il primo che capita (LIKE '%x%' LIMIT 1, senza ORDER BY)"),
    "/admin/aggiungi-pasticceria-bar": (
        4298, "genitore ahn_ = il primo che capita (LIKE '%x%' LIMIT 1, senza ORDER BY)"),
    "/admin/eredita-composti-v2": (
        6720, "versione del 01/12 della prima rotta: madre per parola invece che per sottostringa, "
              "ma poi ancora il nodo PIU' RICCO con LIKE '%madre%' LIMIT 1 ('latte intero' -> "
              "fiocchi di latte, 'aceto di X' -> aceto di lampone). Sceglie i nodi SENZA composti: "
              "dopo la bonifica 14a ricopierebbe gli stessi errori"),
}

_MOTIVO = ("Rotta di eredita' dei composti aromatici DISATTIVATA (lotto 14, revisore 25/12). "
           "Copiava i composti da un genitore scelto per sottostringa del nome e preso come il piu' "
           "ricco o il primo a caso: cosi' 'melanzana' ha ricevuto i composti della mela e 22 aceti "
           "quelli del lampone. Richiamata dopo la bonifica 14a ricopierebbe gli stessi errori. "
           "Nessuna lettura e nessuna scrittura sul database. Un'eredita' futura passa solo da "
           "eredita_composti.eredita_composti() (genitore per id o nome esatto, origine "
           "'ereditato:<id>'), dopo l'approvazione del revisore.")


def risposta_rotta_disattivata(rotta):
    """Risposta 410 delle rotte spente: spiegazione + codice. Non tocca il database."""
    from flask import jsonify
    riga, causa = ROTTE_DISATTIVATE.get(rotta, (None, ""))
    return jsonify({
        "disattivato": True,
        "codice": CODICE_ROTTA_DISATTIVATA,
        "strumento": rotta,
        "motivo": _MOTIVO,
        "causa": causa,
        "codice_originale": f"origin/master aa25662, routes/admin_migrazioni.py riga {riga}" if riga else "",
    }), 410


# ── Lettura di composti_stato: STESSE regole in Python e nella funzione SQL del trigger ──────
# (revisore 26/12, sezione 6: «rendere uguale il numero massimo di livelli decodificati»).
# Il valore di riferimento e' quello salvato nella colonna JSONB nodes.data: la funzione SQL lo riceve
# come jsonb, Python come lo restituisce psycopg2 (oggetto -> dict, stringa JSON -> str, ...).
# Da li' entrambe:
#   1. decodificano AL MASSIMO LIVELLI_TESTO (=2) livelli di testo JSON: se il valore e' una stringa,
#      la leggono come JSON; se ne esce ancora una stringa, una seconda volta; poi basta;
#   2. accettano come JSON esattamente cio' che accetta l'input jsonb di Postgres (provato su 16 e 18):
#      niente NaN/Infinity, niente \u0000, niente surrogati isolati, numeri entro i limiti di numeric;
#   3. tolgono ai bordi di composti_stato gli stessi caratteri (_SPAZI: gli spazi di str.strip() di
#      Python, elencati qui per non dipendere dalla versione) e confrontano in minuscolo SOLO ASCII
#      (non lower() di Postgres, che dipende dalla locale: in en_US 'İ' diventa 'i').
# tests/test_eredita_composti_parita.py confronta le due implementazioni su una tabella di casi.
LIVELLI_TESTO = 2
_SPAZI = ("\t\n\x0b\x0c\r\x1c\x1d\x1e\x1f \x85\xa0\u1680\u2000\u2001\u2002\u2003\u2004\u2005"
          "\u2006\u2007\u2008\u2009\u200a\u2028\u2029\u202f\u205f\u3000")
_MAIUSCOLE_ASCII = "ABCDEFGHIJKLMNOPQRSTUVWXYZ"
_MINUSCOLE_ASCII = _MAIUSCOLE_ASCII.lower()
_IN_MINUSCOLO_ASCII = str.maketrans(_MAIUSCOLE_ASCII, _MINUSCOLE_ASCII)
_TESTO_NON_JSONB = re.compile("[\x00\ud800-\udfff]")   # \u0000 e surrogati isolati: jsonb li rifiuta
# limiti del tipo numeric di Postgres (documentazione, «Numeric Types»): 131072 cifre prima della
# virgola, 16383 dopo; oltre, l'input jsonb da' «value overflows numeric format»
_NUMERIC_CIFRE_INTERE = 131072
_NUMERIC_CIFRE_DECIMALI = 16383


def _numero_jsonb(testo):
    try:
        d = Decimal(testo)
        intere = d.adjusted() + 1 if d else 1
        decimali = max(0, -d.as_tuple().exponent)
    except Exception as e:
        raise ValueError(testo[:40]) from e
    if intere > _NUMERIC_CIFRE_INTERE or decimali > _NUMERIC_CIFRE_DECIMALI:
        raise ValueError("numero fuori dai limiti di numeric")
    return d


def _costante_non_jsonb(nome):
    raise ValueError(nome)   # NaN, Infinity, -Infinity: Python li accetta, jsonb no


def _json_come_jsonb(testo):
    """json.loads con le regole dell'input jsonb di Postgres; ValueError se Postgres lo rifiuterebbe."""
    v = json.loads(testo, parse_int=_numero_jsonb, parse_float=_numero_jsonb,
                   parse_constant=_costante_non_jsonb)
    pila = [v]
    while pila:   # senza ricorsione: la profondita' l'ha gia' limitata json.loads
        x = pila.pop()
        if isinstance(x, str):
            if _TESTO_NON_JSONB.search(x):
                raise ValueError("carattere che jsonb non accetta")
        elif isinstance(x, dict):
            pila.extend(x.keys())
            pila.extend(x.values())
        elif isinstance(x, list):
            pila.extend(x)
    return v


def dato_bloccante(data, rigoroso=True):
    """True se il campo data di un nodo vieta nuovi composti. Lettura CONSERVATIVA (revisore 26/12):
    - None (NULL o JSON null) o composti_stato assente/null: nessuno stato -> False;
    - dict, oppure testo JSON fino a LIVELLI_TESTO livelli ('{...}' e '"{...}"'), oppure bytes utf-8
      (letti come il testo che contengono);
    - composti_stato testo: bloccato se, tolti _SPAZI ai bordi e in minuscolo ASCII, vale
      'non_disponibile';
    - tutto il resto (JSON malformato o che jsonb rifiuta, testo vuoto, ancora testo dopo due livelli,
      lista, numero, composti_stato non testo): valore illeggibile -> `rigoroso` (True di default: si
      considera bloccato e non si scrive; False solo per il nodo di arrivo nel trigger).
    Stesse regole, livello per livello, della funzione SQL matter_composti_bloccati_dato(d, rigoroso)."""
    if data is None:
        return False
    if isinstance(data, (bytes, bytearray, memoryview)):
        try:
            data = bytes(data).decode("utf-8")
        except UnicodeDecodeError:
            return rigoroso
    for _ in range(LIVELLI_TESTO):   # stesso ciclo della funzione SQL (FOR i IN 1..LIVELLI_TESTO)
        if not isinstance(data, str):
            break
        try:
            data = _json_come_jsonb(data)
        except (ValueError, RecursionError):
            return rigoroso
        if data is None:
            return False
    if not isinstance(data, dict):
        return rigoroso
    stato = data.get("composti_stato")
    if stato is None:
        return False
    if not isinstance(stato, str):
        return rigoroso
    return stato.strip(_SPAZI).translate(_IN_MINUSCOLO_ASCII) == STATO_NON_DISPONIBILE


def composti_bloccati(cur, node_id, segnaposto="%s"):
    """True se il nodo vieta nuovi composti (dato_bloccante) o se lo stato NON si riesce a leggere
    (errore del database, riga di forma inattesa): in dubbio si blocca, non si scrive.
    False solo se il nodo non esiste (lo crea il percorso stesso: nessuno stato) o se lo stato
    letto non vieta. Driver in produzione: psycopg2 (requirements.txt), su cui e' provato:
    cursore psycopg2 (execute() ritorna None, riga tupla, data JSONB -> dict) e oggetto
    compatibile sqlite di db.py (segnaposto '?', execute() ritorna il risultato, riga dict)."""
    try:
        ris = cur.execute(f"SELECT data FROM nodes WHERE id={segnaposto}", (node_id,))
        r = ris.fetchone() if ris is not None and hasattr(ris, "fetchone") else cur.fetchone()
        if r is None:
            return False
        data = r["data"] if hasattr(r, "keys") else r[0]
    except Exception as e:   # anche un errore di lettura e' "non so": si blocca
        _log.warning("composti_bloccati(%r): stato non leggibile (%s), considerato bloccato",
                     node_id, type(e).__name__)
        return True
    return dato_bloccante(data)


class EreditaRifiutata(ValueError):
    """Eredita' rifiutata dalle regole. .codice dice quale regola."""

    def __init__(self, codice, messaggio):
        super().__init__(messaggio)
        self.codice = codice


def _dict(data):
    if isinstance(data, dict):
        return dict(data)
    if isinstance(data, str) and data.strip():
        try:
            v = json.loads(data)
            return dict(v) if isinstance(v, dict) else {}
        except ValueError:
            return {}
    return {}


def _risolvi_genitore(cur, genitore_id, genitore_nome):
    if (genitore_id is None) == (genitore_nome is None):
        raise EreditaRifiutata("PARAMETRI", "indica il genitore con UNO tra genitore_id e genitore_nome")
    if genitore_id is not None:
        if not isinstance(genitore_id, str) or not genitore_id.strip() or genitore_id != genitore_id.strip():
            raise EreditaRifiutata("PARAMETRI", "genitore_id vuoto o con spazi")
        cur.execute("SELECT type FROM nodes WHERE id=%s", (genitore_id,))   # uguaglianza, niente LIKE
        r = cur.fetchone()
        if not r:
            raise EreditaRifiutata("GENITORE_NON_TROVATO", f"nessun nodo con id {genitore_id!r}")
        if r[0] not in TIPI_GENITORE:   # stessa regola della ricerca per nome
            raise EreditaRifiutata("GENITORE_TIPO_NON_AMMESSO",
                                   f"{genitore_id} e' di tipo {r[0]!r}: il genitore deve essere "
                                   f"{' o '.join(TIPI_GENITORE)}")
        return genitore_id
    if not isinstance(genitore_nome, str) or not genitore_nome.strip():
        raise EreditaRifiutata("PARAMETRI", "genitore_nome vuoto")
    if "%" in genitore_nome:
        raise EreditaRifiutata("NOME_NON_ESATTO", "il nome del genitore va scritto per intero, senza '%'")
    # NOME ESATTO (intero, maiuscole/spazi ai bordi ignorati). Niente LIKE, niente LIMIT 1:
    # se i nodi con quel nome sono piu' di uno, si rifiuta e si chiede l'id.
    cur.execute("""SELECT id FROM nodes WHERE type IN %s
                   AND lower(trim(name)) = lower(trim(%s)) ORDER BY id""", (TIPI_GENITORE, genitore_nome))
    righe = [r[0] for r in cur.fetchall()]
    if not righe:
        raise EreditaRifiutata("GENITORE_NON_TROVATO",
                               f"nessun ingrediente si chiama esattamente {genitore_nome!r}")
    if len(righe) > 1:
        raise EreditaRifiutata("GENITORE_AMBIGUO",
                               f"{len(righe)} nodi si chiamano {genitore_nome!r} ({', '.join(righe)}): usa l'id")
    return righe[0]


def eredita_composti(cur, figlio_id, *, genitore_id=None, genitore_nome=None, esegui=False):
    """Copia gli archi contiene_composto del genitore sul figlio, con data.origine='ereditato:<id>'.

    - genitore: SOLO id esplicito o nome esatto (vedi _risolvi_genitore);
    - genitore di tipo TIPI_GENITORE, figlio di tipo TIPI_FIGLIO (anche se indicati per id);
    - il figlio deve esistere e NON avere composti_stato='non_disponibile' (lettura conservativa);
    - il genitore deve avere composti propri: se i suoi archi sono a loro volta ereditati si
      rifiuta (si eredita dal genitore originale, non da una copia);
    - dry-run di default: con esegui=False non scrive nulla. Non fa commit (lo decide chi chiama).
    Ritorna un dizionario con il conteggio; alza EreditaRifiutata se una regola non e' rispettata.
    Oggi nessuna rotta lo chiama."""
    if not isinstance(figlio_id, str) or not figlio_id.strip():
        raise EreditaRifiutata("PARAMETRI", "figlio_id vuoto")
    gid = _risolvi_genitore(cur, genitore_id, genitore_nome)
    if gid == figlio_id:
        raise EreditaRifiutata("STESSO_NODO", "il figlio non puo' ereditare da se stesso")
    cur.execute("SELECT type, data FROM nodes WHERE id=%s", (figlio_id,))
    r = cur.fetchone()
    if not r:
        raise EreditaRifiutata("FIGLIO_NON_TROVATO", f"nessun nodo con id {figlio_id!r}")
    if r[0] not in TIPI_FIGLIO:
        raise EreditaRifiutata("FIGLIO_TIPO_NON_AMMESSO",
                               f"{figlio_id} e' di tipo {r[0]!r}: eredita solo un nodo "
                               f"{' o '.join(TIPI_FIGLIO)}")
    if dato_bloccante(r[1]):
        raise EreditaRifiutata("FIGLIO_BLOCCATO",
                               f"{figlio_id} ha composti_stato='non_disponibile' (o un data illeggibile): "
                               "nessuna eredita' automatica")
    cur.execute("SELECT to_id, data FROM edges WHERE from_id=%s AND relation='contiene_composto' "
                "ORDER BY to_id", (gid,))
    archi = cur.fetchall()
    if not archi:
        raise EreditaRifiutata("GENITORE_SENZA_COMPOSTI", f"{gid} non ha archi contiene_composto")
    if any(str(_dict(d).get("origine", "")).startswith(PREFISSO_ORIGINE) for _, d in archi):
        raise EreditaRifiutata("GENITORE_EREDITATO",
                               f"i composti di {gid} sono a loro volta ereditati: indica il genitore originale")
    origine = PREFISSO_ORIGINE + gid
    cur.execute("SELECT to_id FROM edges WHERE from_id=%s AND relation='contiene_composto'", (figlio_id,))
    gia = {x[0] for x in cur.fetchall()}
    da_copiare = [(to_id, d) for to_id, d in archi if to_id not in gia]
    scritti = 0
    if esegui:
        for to_id, d in da_copiare:
            nuovo = _dict(d)
            if nuovo.get("origine") and nuovo["origine"] != origine:
                nuovo["origine_nel_genitore"] = nuovo["origine"]
            nuovo["origine"] = origine
            cur.execute("""INSERT INTO edges (from_id, to_id, relation, data)
                           VALUES (%s, %s, 'contiene_composto', %s)
                           ON CONFLICT (from_id, to_id, relation) DO NOTHING""",
                        (figlio_id, to_id, json.dumps(nuovo, ensure_ascii=False)))
            scritti += cur.rowcount if cur.rowcount and cur.rowcount > 0 else 0
    return {"figlio": figlio_id, "genitore": gid, "origine": origine, "esegui": bool(esegui),
            "archi_del_genitore": len(archi), "gia_presenti": len(archi) - len(da_copiare),
            "archi_da_copiare": len(da_copiare), "archi_scritti": scritti}


# ── Difesa nel DATABASE (correzione 3 del revisore 26/12) ────────────────────────────────────
# Le guardie qui sopra stanno nel codice: non vedono SQL dinamico, script esterni, la console.
# Questo trigger sta in Postgres e vale per QUALSIASI scrittura su edges, anche un INSERT a mano.
# Direzione (grafo/schema.sql e tutti i percorsi del repo): contiene_composto va
# dall'ingrediente (from_id) al Composto (to_id). Quindi:
#   - from_id: rifiutato se il nodo ha composti_stato 'non_disponibile' O un data illeggibile
#     (stesse regole conservative di dato_bloccante);
#   - to_id: rifiutato se il nodo ha composti_stato 'non_disponibile' (arco al contrario verso un
#     nodo svuotato); qui un data illeggibile NON blocca, per non fermare gli import sui Composto.
# Migrazione idempotente (CREATE OR REPLACE + DROP/CREATE del trigger nella stessa transazione),
# eseguita SOLO a mano col comando `flask migra-difesa-composti` (app.py), come le altre: NON
# all'avvio, NON in grafo/schema.sql. Tocca solo il catalogo: nessuna riga di nodes/edges cambia.
FUNZIONE_DATO = "matter_composti_bloccati_dato"
FUNZIONE_TRIGGER = "matter_difesa_composti"
TRIGGER = "matter_difesa_composti_edges"

def _letterale_sql(caratteri):
    return "E'" + "".join(f"\\u{ord(c):04x}" for c in caratteri) + "'"


# Corpo generato dalle stesse costanti di dato_bloccante (LIVELLI_TESTO, _SPAZI, ASCII): un livello
# in piu' o uno spazio in meno da una parte sola fa fallire tests/test_eredita_composti_parita.py.
# I letterali E'\uXXXX' richiedono un database UTF8 (la produzione: PASSO 0); altrove la migrazione
# si ferma (verifica_difesa prova la funzione sui CAMPIONI_VERIFICA).
_CORPO_DATO = f"""
DECLARE s jsonb;
BEGIN
  IF d IS NULL OR jsonb_typeof(d) = 'null' THEN RETURN false; END IF;
  FOR i IN 1..{LIVELLI_TESTO} LOOP
    EXIT WHEN jsonb_typeof(d) <> 'string';
    BEGIN
      d := (d #>> '{{}}')::jsonb;
    EXCEPTION WHEN others THEN RETURN rigoroso;
    END;
    IF jsonb_typeof(d) = 'null' THEN RETURN false; END IF;
  END LOOP;
  IF jsonb_typeof(d) <> 'object' THEN RETURN rigoroso; END IF;
  s := d -> 'composti_stato';
  IF s IS NULL OR jsonb_typeof(s) = 'null' THEN RETURN false; END IF;
  IF jsonb_typeof(s) <> 'string' THEN RETURN rigoroso; END IF;
  RETURN translate(btrim(s #>> '{{}}', {_letterale_sql(_SPAZI)}),
                   '{_MAIUSCOLE_ASCII}', '{_MINUSCOLE_ASCII}') = '{STATO_NON_DISPONIBILE}';
END
"""

_CORPO_TRIGGER = """
DECLARE d jsonb;
BEGIN
  IF NEW.relation IS DISTINCT FROM 'contiene_composto' THEN RETURN NEW; END IF;
  EXECUTE format('SELECT data FROM %I.nodes WHERE id = $1', TG_TABLE_SCHEMA) INTO d USING NEW.from_id;
  IF matter_composti_bloccati_dato(d, true) THEN
    RAISE EXCEPTION 'contiene_composto rifiutato: il nodo % ha composti_stato non_disponibile o un data illeggibile', NEW.from_id
      USING ERRCODE = 'check_violation', HINT = 'lotto 14: nessun composto automatico su un nodo svuotato dalla bonifica';
  END IF;
  EXECUTE format('SELECT data FROM %I.nodes WHERE id = $1', TG_TABLE_SCHEMA) INTO d USING NEW.to_id;
  IF matter_composti_bloccati_dato(d, false) THEN
    RAISE EXCEPTION 'contiene_composto rifiutato: il nodo di arrivo % ha composti_stato non_disponibile', NEW.to_id
      USING ERRCODE = 'check_violation', HINT = 'lotto 14: arco al contrario verso un nodo svuotato';
  END IF;
  RETURN NEW;
END
"""

MIGRAZIONE_DIFESA = (
    "SET LOCAL lock_timeout = '5s'",
    f"CREATE OR REPLACE FUNCTION {FUNZIONE_DATO}(d jsonb, rigoroso boolean) RETURNS boolean "
    f"LANGUAGE plpgsql IMMUTABLE AS $fn${_CORPO_DATO}$fn$",
    f"CREATE OR REPLACE FUNCTION {FUNZIONE_TRIGGER}() RETURNS trigger "
    f"LANGUAGE plpgsql AS $fn${_CORPO_TRIGGER}$fn$",
    f"DROP TRIGGER IF EXISTS {TRIGGER} ON edges",
    f"CREATE TRIGGER {TRIGGER} BEFORE INSERT OR UPDATE ON edges "
    f"FOR EACH ROW EXECUTE PROCEDURE {FUNZIONE_TRIGGER}()",
)
ANNULLA_DIFESA = (   # toglie solo trigger e funzioni: nessun dato coinvolto
    "SET LOCAL lock_timeout = '5s'",
    f"DROP TRIGGER IF EXISTS {TRIGGER} ON edges",
    f"DROP FUNCTION IF EXISTS {FUNZIONE_TRIGGER}()",
    f"DROP FUNCTION IF EXISTS {FUNZIONE_DATO}(jsonb, boolean)",
)
# tgtype di pg_trigger: ROW (1) + BEFORE (2) + INSERT (4) + UPDATE (16)
_TGTYPE_ATTESO = 1 | 2 | 4 | 16

# Valori jsonb (come testo) su cui verifica_difesa prova la funzione installata contro dato_bloccante:
# un caso per ramo, i due livelli di testo, uno spazio non ASCII (in un database non UTF8 la funzione
# non funziona e la migrazione si ferma). Esito atteso calcolato da Python, mai scritto a mano.
_ND = '{"composti_stato": "non_disponibile"}'
CAMPIONI_VERIFICA = (
    _ND,
    '{"composti_stato": "\\u3000Non_Disponibile\\t"}',
    '{"composti_stato": "verificato"}',
    "{}",
    "null",
    "[1]",
    json.dumps(_ND),                                              # testo JSON (1 livello)
    json.dumps(json.dumps('{"composti_stato": "verificato"}')),   # doppio JSON (2 livelli)
    json.dumps(json.dumps(json.dumps("{}"))),                     # triplo: oltre LIVELLI_TESTO
    json.dumps('{"composti_stato": "verificato", "x": NaN}'),     # JSON che jsonb rifiuta
)


def esiti_attesi_campioni():
    """[(testo jsonb, atteso rigoroso, atteso non rigoroso)]: il valore come lo darebbe psycopg2."""
    return [(t, dato_bloccante(json.loads(t), True), dato_bloccante(json.loads(t), False))
            for t in CAMPIONI_VERIFICA]


def md5_migrazione():
    """Impronta del testo della migrazione (per il revisore: si autorizza QUESTO testo)."""
    return hashlib.md5(";\n".join(MIGRAZIONE_DIFESA).encode("utf-8")).hexdigest()


def assicura_difesa(cur):
    """Crea/aggiorna funzioni e trigger sul cursore del chiamante. NON committa."""
    for istruzione in MIGRAZIONE_DIFESA:
        cur.execute(istruzione)


def annulla_difesa(cur):
    for istruzione in ANNULLA_DIFESA:
        cur.execute(istruzione)


def verifica_difesa(cur):
    """Legge dal catalogo (schema corrente) cio' che c'e' davvero e lo confronta con il codice, poi
    prova la funzione installata sui CAMPIONI_VERIFICA contro dato_bloccante.
    Ritorna l'elenco delle differenze: vuoto = difesa attiva e identica a questo file. Se la funzione
    non gira (database non UTF8) la transazione resta in errore: chi chiama annulla (come il comando)."""
    diff = []
    cur.execute("""SELECT p.proname, md5(p.prosrc) FROM pg_proc p
                   WHERE p.pronamespace = (SELECT oid FROM pg_namespace WHERE nspname = current_schema())
                   AND p.proname = ANY(%s)""", ([FUNZIONE_DATO, FUNZIONE_TRIGGER],))
    trovate = dict(cur.fetchall())
    for nome, corpo in ((FUNZIONE_DATO, _CORPO_DATO), (FUNZIONE_TRIGGER, _CORPO_TRIGGER)):
        if nome not in trovate:
            diff.append(f"funzione {nome} assente")
        elif trovate[nome] != hashlib.md5(corpo.encode("utf-8")).hexdigest():
            diff.append(f"funzione {nome} con un corpo diverso da quello del codice")
    cur.execute("""SELECT t.tgtype, t.tgenabled, p.proname FROM pg_trigger t
                   JOIN pg_class c ON c.oid = t.tgrelid JOIN pg_proc p ON p.oid = t.tgfoid
                   WHERE c.relname = 'edges' AND t.tgname = %s AND NOT t.tgisinternal
                   AND c.relnamespace = (SELECT oid FROM pg_namespace WHERE nspname = current_schema())""",
                (TRIGGER,))
    r = cur.fetchone()
    if not r:
        diff.append(f"trigger {TRIGGER} assente su edges")
    else:
        if r[0] != _TGTYPE_ATTESO:
            diff.append(f"trigger {TRIGGER}: tipo {r[0]} invece di {_TGTYPE_ATTESO} (BEFORE INSERT OR UPDATE, ROW)")
        if r[1] != "O":
            diff.append(f"trigger {TRIGGER} non attivo (tgenabled={r[1]!r})")
        if r[2] != FUNZIONE_TRIGGER:
            diff.append(f"trigger {TRIGGER} chiama {r[2]} invece di {FUNZIONE_TRIGGER}")
    if FUNZIONE_DATO in trovate:   # ultima: se la funzione non gira, la transazione resta da annullare
        try:
            for testo, rig, non_rig in esiti_attesi_campioni():
                cur.execute(f"SELECT {FUNZIONE_DATO}(%s::jsonb, true), {FUNZIONE_DATO}(%s::jsonb, false)",
                            (testo, testo))
                if tuple(cur.fetchone()) != (rig, non_rig):
                    diff.append(f"funzione {FUNZIONE_DATO}: esito diverso da dato_bloccante su {testo!r}")
        except Exception as e:
            diff.append(f"funzione {FUNZIONE_DATO} non eseguibile ({type(e).__name__}: "
                        f"{str(e).splitlines()[0][:120]}): serve un database UTF8")
    return diff


def archi_gia_in_conflitto(cur):
    """Quanti archi contiene_composto GIA' presenti partono da un nodo bloccato (dopo la bonifica 14a
    dovrebbero essere 0). Il trigger non li tocca, ma da li' in poi un UPDATE su di loro e' rifiutato.
    Da chiamare dopo assicura_difesa (usa la funzione SQL)."""
    cur.execute(f"""SELECT COUNT(*) FROM edges e JOIN nodes n ON n.id = e.from_id
                    WHERE e.relation = 'contiene_composto' AND {FUNZIONE_DATO}(n.data, true)""")
    return cur.fetchone()[0]
