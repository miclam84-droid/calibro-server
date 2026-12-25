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
import json

STATO_NON_DISPONIBILE = "non_disponibile"
PREFISSO_ORIGINE = "ereditato:"
CODICE_ROTTA_DISATTIVATA = "EREDITA_COMPOSTI_DISATTIVATA"
_TIPI = ("Ingrediente", "Prodotto")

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


def stato_composti(data):
    """Valore di data.composti_stato (data puo' essere dict, testo JSON o None)."""
    if isinstance(data, str):
        try:
            data = json.loads(data)
        except ValueError:
            return None
    if isinstance(data, dict):
        return data.get("composti_stato")
    return None


def composti_bloccati(cur, node_id, segnaposto="%s"):
    """True se il nodo esiste e ha composti_stato = 'non_disponibile'.
    segnaposto='?' per l'oggetto compatibile sqlite di db.carica_grafo()."""
    ris = cur.execute(f"SELECT data FROM nodes WHERE id={segnaposto}", (node_id,))
    # cursore psycopg2: execute() ritorna None; oggetto compatibile sqlite: ritorna un cursore
    r = ris.fetchone() if ris is not None and hasattr(ris, "fetchone") else cur.fetchone()
    if not r:
        return False
    data = r["data"] if hasattr(r, "keys") else r[0]
    return stato_composti(data) == STATO_NON_DISPONIBILE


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
        cur.execute("SELECT id FROM nodes WHERE id=%s", (genitore_id,))   # uguaglianza, niente LIKE
        if not cur.fetchone():
            raise EreditaRifiutata("GENITORE_NON_TROVATO", f"nessun nodo con id {genitore_id!r}")
        return genitore_id
    if not isinstance(genitore_nome, str) or not genitore_nome.strip():
        raise EreditaRifiutata("PARAMETRI", "genitore_nome vuoto")
    if "%" in genitore_nome:
        raise EreditaRifiutata("NOME_NON_ESATTO", "il nome del genitore va scritto per intero, senza '%'")
    # NOME ESATTO (intero, maiuscole/spazi ai bordi ignorati). Niente LIKE, niente LIMIT 1:
    # se i nodi con quel nome sono piu' di uno, si rifiuta e si chiede l'id.
    cur.execute("""SELECT id FROM nodes WHERE type IN %s
                   AND lower(trim(name)) = lower(trim(%s)) ORDER BY id""", (_TIPI, genitore_nome))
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
    - il figlio deve esistere e NON avere composti_stato='non_disponibile';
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
    cur.execute("SELECT data FROM nodes WHERE id=%s", (figlio_id,))
    r = cur.fetchone()
    if not r:
        raise EreditaRifiutata("FIGLIO_NON_TROVATO", f"nessun nodo con id {figlio_id!r}")
    if stato_composti(r[0]) == STATO_NON_DISPONIBILE:
        raise EreditaRifiutata("FIGLIO_BLOCCATO",
                               f"{figlio_id} ha composti_stato='non_disponibile': nessuna eredita' automatica")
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
