"""Guardia statica della quarantena: analisi per SINGOLA query (revisore 20/12, punto B;
correzioni del quarto giro: parametro giusto e alias giusto).

Per ogni chiamata .execute/.executemany del sorgente ricostruisce il testo SQL della sua
istruzione (stringhe, f-string, concatenazioni, variabili assegnate nella stessa funzione,
liste unite con join) e decide se QUELLA query legge la tabella ricette (FROM ricette,
JOIN ricette, oppure «, ricette» in un elenco di tabelle). Se sì, la query è protetta solo se:

  (a) l'SQL di quella stessa istruzione contiene sql_escludi(colonna) e:
      - la colonna appartiene a OGNI istanza della tabella ricette nella query: «alias.id»
        vale solo se «alias» è il nome dato a ricette (FROM ricette alias / AS alias / JOIN
        ricette alias); «id» senza alias vale solo se la query ha una sola tabella, ricette,
        e un solo SELECT (niente JOIN, elenchi di tabelle, sottoquery, UNION);
      - il filtro sta nella WHERE, fuori da parentesi, e nella query non c'è un OR fuori da
        parentesi (un «a OR b AND filtro» lascerebbe passare «a»);
      - nessun pezzo di testo non ricostruibile sta fuori da parentesi, niente commenti SQL;
      - scritto nell'espressione passata a execute, oppure in una variabile assegnata UNA
        sola volta, con le aggiunte (+=, append, extend) in un blocco che contiene la execute
        (un'aggiunta dentro un if che non contiene la query non conta; un sql_escludi presente
        in un solo ramo di un "a if c else b" non conta); oppure
  (b) la query cerca per id e il valore legato al segnaposto ESATTO di quella condizione è
      stato controllato con ricetta_visibile(X) prima della query (un «if not
      ricetta_visibile(X): return/raise/continue/abort» in un blocco che contiene la query,
      oppure la query dentro un «if ... and ricetta_visibile(X)»; X non riassegnato in mezzo).
      Il segnaposto si trova contando i %s/? nel testo: serve il testo ESATTO e ordinato
      (stringhe costanti, concatenazioni, f-string i cui valori sono testo esatto o
      sql_escludi, variabili assegnate una volta), un solo tipo di segnaposto, nessun segnaposto dentro
      letterali, parametri scritti come tupla/lista con lo stesso numero di elementi, una sola
      tabella (ricette, o un suo alias sulla colonna), nessun OR, la condizione nella WHERE.
      Se c'è più di una condizione sull'id, TUTTE devono avere il loro parametro controllato.
      Se una di queste cose non si può stabilire, la query è NON protetta (fail-closed).

In più: ogni stringa del file che contiene FROM/JOIN ricette deve finire in una execute
riconosciuta; una stringa SQL su ricette usata in un altro modo è segnalata.

Limite, dichiarato: è un controllo STATICO EURISTICO sul codice, non un parser SQL né
un'analisi semantica completa (non segue i valori tra funzioni diverse; un pezzo non
ricostruibile DENTRO parentesi è accettato). Nel dubbio dichiara non protetto. È affiancato
dalle prove di comportamento (db finto, sqlite, Postgres locale) che interrogano davvero i canali.
"""
import ast
import re

# Marcatori nel testo ricostruito (non sono SQL, non somigliano a segnaposti).
IGNOTO = "\u27e8IGNOTO\u27e9"  # pezzo di testo che la guardia non sa ricostruire
ESCL = "\u27e8ESCL\u27e9"    # punto in cui sta un sql_escludi(...)

RE_RICETTE = re.compile(r"\b(FROM|JOIN)\s+ricette(?![_A-Za-z0-9])", re.I)  # stringhe orfane
RE_RICETTE_TABELLA = re.compile(
    r"(?:\bFROM|\bJOIN|,)\s*ricette(?![_A-Za-z0-9])(?:\s+(?:AS\s+)?([A-Za-z_][A-Za-z0-9_]*))?", re.I)
RE_COLONNA_ID = re.compile(r"(?:[A-Za-z_][A-Za-z0-9_]*\.)?id")
RE_ID_COND = re.compile(r"(?<![_A-Za-z0-9.])(?:([A-Za-z_][A-Za-z0-9_]*)\.)?id\s*=\s*(%s|\?)", re.I)
RE_SEGNAPOSTO = re.compile(r"%s|\?")
RE_LETTERALE = re.compile(r"'(?:[^']|'')*'")
_NON_ALIAS = {"where", "join", "left", "right", "inner", "outer", "full", "cross", "natural",
              "on", "using", "order", "group", "limit", "offset", "having", "union", "window",
              "for", "returning", "set", "values"}
_CLAUSOLE = re.compile(r"\b(SELECT|FROM|JOIN|ON|WHERE|GROUP|ORDER|LIMIT|OFFSET|HAVING|UNION|RETURNING)\b", re.I)
_ESECUTORI = {"execute", "executemany"}
_USCITE = (ast.Return, ast.Raise, ast.Continue, ast.Break)


def _profondita(sql):
    """Per ogni carattere, il livello di parentesi; None se le parentesi non tornano."""
    liv, out = 0, []
    for ch in sql:
        if ch == ")":
            liv -= 1
        if liv < 0:
            return None
        out.append(liv)
        if ch == "(":
            liv += 1
    return out if liv == 0 else None


def _clausola_a(sql, prof, pos):
    """Ultima parola-chiave di clausola a livello 0 prima di pos (WHERE, SELECT, ON...)."""
    ultima = None
    for m in _CLAUSOLE.finditer(sql, 0, pos):
        if prof[m.start()] == 0:
            ultima = m.group(1).upper()
    return ultima


def struttura(sql):
    """Analisi strutturale minima del testo ricostruito. None = non determinabile."""
    if "--" in sql or "/*" in sql:
        return None
    pulito = RE_LETTERALE.sub(lambda m: "'" + "_" * (len(m.group()) - 2) + "'", sql)
    if "'" in RE_LETTERALE.sub("", sql):   # apice spaiato
        return None
    prof = _profondita(pulito)
    if prof is None:
        return None
    istanze = []
    for m in RE_RICETTE_TABELLA.finditer(pulito):
        alias = m.group(1)
        if alias and alias.lower() in _NON_ALIAS:
            alias = None
        istanze.append(alias or "ricette")
    n_tabelle = len(re.findall(r"\b(?:FROM|JOIN)\b", pulito, re.I))
    elenco = re.search(r"\bFROM\s+[A-Za-z_][A-Za-z0-9_]*(?:\s+(?:AS\s+)?[A-Za-z_][A-Za-z0-9_]*)?\s*,", pulito, re.I)
    if elenco and elenco.group().split()[-1].rstrip(",").lower() in _NON_ALIAS:
        elenco = None
    n_select = len(re.findall(r"\bSELECT\b", pulito, re.I))
    una_tabella = (len(istanze) == 1 and n_tabelle == 1 and not elenco and n_select == 1
                   and not re.search(r"\bUNION\b", pulito, re.I))
    or_livello0 = any(prof[m.start()] == 0 for m in re.finditer(r"\bOR\b", pulito, re.I))
    ignoto_livello0 = any(prof[m.start()] == 0 for m in re.finditer(re.escape(IGNOTO), pulito))
    filtri = [(prof[m.start()] == 0 and _clausola_a(pulito, prof, m.start()) == "WHERE")
              for m in re.finditer(re.escape(ESCL), pulito)]
    return {"testo": pulito, "prof": prof, "istanze": istanze, "una_tabella": una_tabella,
            "or": or_livello0, "or_ovunque": bool(re.search(r"\bOR\b", pulito, re.I)),
            "ignoto": ignoto_livello0, "filtri": filtri}


def _copre(colonna, st):
    """Istanze di ricette coperte da sql_escludi(colonna) in questa query."""
    if colonna is None or not RE_COLONNA_ID.fullmatch(colonna):
        return set()
    if "." in colonna:
        alias = colonna.split(".")[0]
        return {alias} if alias in st["istanze"] else set()
    return set(st["istanze"]) if st["una_tabella"] else set()


def _norm(e):
    """Forma canonica di un'espressione «valore»: r.get("k") e r["k"] sono la stessa cosa;
    str(x)/int(x) valgono x."""
    if isinstance(e, ast.Name):
        return e.id
    if isinstance(e, ast.Subscript) and isinstance(e.slice, ast.Constant):
        return f"{_norm(e.value)}[{e.slice.value!r}]"
    if (isinstance(e, ast.Call) and isinstance(e.func, ast.Attribute) and e.func.attr == "get"
            and e.args and isinstance(e.args[0], ast.Constant)):
        return f"{_norm(e.func.value)}[{e.args[0].value!r}]"
    if (isinstance(e, ast.Call) and isinstance(e.func, ast.Name) and e.func.id in ("str", "int")
            and len(e.args) == 1):
        return _norm(e.args[0])
    if isinstance(e, ast.Attribute):
        return f"{_norm(e.value)}.{e.attr}"
    return ast.dump(e)


class _Analisi:
    def __init__(self, src):
        self.albero = ast.parse(src)
        self.padre = {}
        for n in ast.walk(self.albero):
            for c in ast.iter_child_nodes(n):
                self.padre[c] = n
        self.visitati = set()  # id() delle stringhe SQL raggiunte da una execute

    # ------------------------------------------------------------------ struttura
    def funzione(self, n):
        while n in self.padre:
            n = self.padre[n]
            if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
                return n
        return self.albero

    def nome_funzione(self, n):
        f = self.funzione(n)
        return getattr(f, "name", "<modulo>")

    def _blocco(self, stmt):
        """(id del nodo padre, nome del campo lista) che contiene lo statement."""
        p = self.padre.get(stmt)
        if p is None:
            return None
        for campo, val in ast.iter_fields(p):
            if isinstance(val, list) and any(x is stmt for x in val):
                return (id(p), campo)
        return None

    def blocchi_antenati(self, n):
        """Tutti i blocchi (liste di statement) che contengono n, fino al modulo."""
        out = set()
        cur = n
        while cur in self.padre:
            if isinstance(cur, ast.stmt):
                b = self._blocco(cur)
                if b:
                    out.add(b)
            cur = self.padre[cur]
        return out

    def stmt_di(self, n):
        while not isinstance(n, ast.stmt) and n in self.padre:
            n = self.padre[n]
        return n

    def domina(self, definizione, chiamata):
        """La definizione è in un blocco che contiene la chiamata, e viene prima."""
        s = self.stmt_di(definizione)
        return (self._blocco(s) in self.blocchi_antenati(chiamata)
                and s.lineno <= self.stmt_di(chiamata).lineno)

    def _scope_nodi(self, scope):
        """Nodi dello scope senza scendere nelle funzioni annidate."""
        pila = list(ast.iter_child_nodes(scope))
        while pila:
            n = pila.pop()
            yield n
            if not isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef, ast.Lambda, ast.ClassDef)):
                pila.extend(ast.iter_child_nodes(n))

    # ------------------------------------------------------------------ definizioni
    def definizioni(self, nome, rif):
        """Definizioni del nome prima di rif, nello scope di rif o in quelli che lo contengono.
        Restituisce (lista di (tipo, valore, stmt), ambigua)."""
        linea = self.stmt_di(rif).lineno
        scope = self.funzione(rif)
        while True:
            defs = []
            for n in self._scope_nodi(scope):
                if not isinstance(n, ast.stmt) or n.lineno >= linea:
                    continue
                if isinstance(n, ast.Assign) and any(isinstance(t, ast.Name) and t.id == nome for t in n.targets):
                    defs.append(("assegna", n.value, n))
                elif isinstance(n, ast.AnnAssign) and isinstance(n.target, ast.Name) and n.target.id == nome and n.value:
                    defs.append(("assegna", n.value, n))
                elif (isinstance(n, ast.AugAssign) and isinstance(n.target, ast.Name) and n.target.id == nome
                      and isinstance(n.op, ast.Add)):
                    defs.append(("aggiunge", n.value, n))
                elif (isinstance(n, ast.Expr) and isinstance(n.value, ast.Call)
                      and isinstance(n.value.func, ast.Attribute)
                      and isinstance(n.value.func.value, ast.Name) and n.value.func.value.id == nome
                      and n.value.func.attr in ("append", "extend", "insert") and n.value.args):
                    v = n.value.args[-1]
                    defs.append(("aggiunge", v, n))
            if defs or scope is self.albero:
                defs.sort(key=lambda d: (d[2].lineno, d[2].col_offset))  # ordine del sorgente
                assegnazioni = [d for d in defs if d[0] == "assegna"]
                return defs, len(assegnazioni) != 1
            scope = self.funzione(scope)

    # ------------------------------------------------------------------ testo SQL
    def risolvi(self, e, chiamata, conta, visti=frozenset()):
        """Ricostruisce il testo statico dell'espressione e trova i sql_escludi.
        Restituisce (parti di testo, [(conta, colonna)]). Ogni sql_escludi lascia nel testo il
        marcatore ESCL, nello stesso ordine della lista; ciò che non si sa ricostruire lascia
        IGNOTO."""
        testo, escl = [], []
        if e is None:
            return testo, escl
        if isinstance(e, ast.Constant) and isinstance(e.value, str):
            self.visitati.add(id(e))
            testo.append(e.value)
        elif isinstance(e, ast.JoinedStr):
            self.visitati.add(id(e))
            for v in e.values:
                if isinstance(v, ast.Constant):
                    testo.append(str(v.value))
                elif isinstance(v, ast.FormattedValue):
                    t, s = self.risolvi(v.value, chiamata, conta, visti)
                    testo.append(" ".join(t) if t else IGNOTO)
                    escl += s
        elif isinstance(e, ast.BinOp) and isinstance(e.op, (ast.Add, ast.Mod)):
            for x in (e.left, e.right):
                t, s = self.risolvi(x, chiamata, conta, visti)
                testo += t
                escl += s
        elif isinstance(e, ast.IfExp):
            t1, s1 = self.risolvi(e.body, chiamata, conta, visti)
            t2, s2 = self.risolvi(e.orelse, chiamata, conta, visti)
            testo += t1 + t2
            in_entrambi = any(c for c, _ in s1) and any(c for c, _ in s2)
            escl += [(conta and in_entrambi, col) for _, col in s1 + s2]
        elif isinstance(e, (ast.List, ast.Tuple)):
            for x in e.elts:
                t, s = self.risolvi(x, chiamata, conta, visti)
                testo += t
                escl += s
        elif isinstance(e, ast.Call):
            f = e.func
            nome_f = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
            if nome_f == "sql_escludi":
                col = e.args[0] if e.args else None
                if col is None and not e.keywords:
                    colonna = "id"
                elif isinstance(col, ast.Constant) and isinstance(col.value, str):
                    colonna = col.value
                else:
                    colonna = None          # colonna non leggibile: non copre niente
                escl.append((conta, colonna))
                testo.append(ESCL)
            elif isinstance(f, ast.Attribute) and f.attr in ("join", "format"):
                t, s = self.risolvi(f.value, chiamata, conta, visti)
                testo += t
                escl += s
                for a in e.args:
                    t, s = self.risolvi(a, chiamata, conta, visti)
                    testo += t
                    escl += s
            else:
                testo.append(IGNOTO)
        elif isinstance(e, ast.Name):
            chiave = (e.id, self.stmt_di(e).lineno)
            if chiave in visti:
                return [IGNOTO], escl
            defs, ambigua = self.definizioni(e.id, e)
            if not defs:
                testo.append(IGNOTO)
            for _tipo, valore, stmt in defs:
                conta_def = conta and not ambigua and self.domina(stmt, chiamata)
                t, s = self.risolvi(valore, chiamata, conta_def, visti | {chiave})
                testo += t
                escl += s
        else:
            testo.append(IGNOTO)
        return testo, escl

    def testo_esatto(self, e, chiamata, visti=frozenset()):
        """Testo SQL ESATTO e ordinato, o None se non si può stabilire con certezza. Serve per
        contare i segnaposti: accetta solo stringhe costanti, concatenazioni con +, f-string i
        cui valori sono a loro volta testo esatto o sql_escludi (che non contiene segnaposti)
        e nomi assegnati una sola volta, senza aggiunte, in un blocco che contiene la query."""
        if isinstance(e, ast.Constant) and isinstance(e.value, str):
            return e.value
        if isinstance(e, ast.BinOp) and isinstance(e.op, ast.Add):
            sx = self.testo_esatto(e.left, chiamata, visti)
            dx = self.testo_esatto(e.right, chiamata, visti)
            return None if sx is None or dx is None else sx + dx
        if isinstance(e, ast.JoinedStr):
            parti = []
            for v in e.values:
                if isinstance(v, ast.Constant):
                    parti.append(str(v.value))
                elif isinstance(v, ast.FormattedValue) and v.format_spec is None and v.conversion == -1:
                    t = self.testo_esatto(v.value, chiamata, visti)
                    if t is None:
                        return None
                    parti.append(t)
                else:
                    return None
            return "".join(parti)
        if isinstance(e, ast.Call):
            f = e.func
            nome_f = f.id if isinstance(f, ast.Name) else (f.attr if isinstance(f, ast.Attribute) else "")
            return ESCL if nome_f == "sql_escludi" else None
        if isinstance(e, ast.Name):
            chiave = (e.id, self.stmt_di(e).lineno)
            if chiave in visti:
                return None
            defs, ambigua = self.definizioni(e.id, e)
            if ambigua or len(defs) != 1 or not self.domina(defs[0][2], chiamata):
                return None
            return self.testo_esatto(defs[0][1], chiamata, visti | {chiave})
        return None

    # ------------------------------------------------------------------ guardie (b)
    @staticmethod
    def _rv(e, negato):
        """Valori X controllati con ricetta_visibile(X) in un test: negato=True cerca
        «not ricetta_visibile(X)» (anche dentro un or), negato=False «ricetta_visibile(X)»
        (anche dentro un and)."""
        out = []

        def e_rv(c):
            return (isinstance(c, ast.Call) and
                    ((isinstance(c.func, ast.Name) and c.func.id == "ricetta_visibile") or
                     (isinstance(c.func, ast.Attribute) and c.func.attr == "ricetta_visibile"))
                    and len(c.args) == 1)

        if negato:
            termini = e.values if isinstance(e, ast.BoolOp) and isinstance(e.op, ast.Or) else [e]
            for x in termini:
                if isinstance(x, ast.UnaryOp) and isinstance(x.op, ast.Not) and e_rv(x.operand):
                    out.append(x.operand.args[0])
        else:
            termini = e.values if isinstance(e, ast.BoolOp) and isinstance(e.op, ast.And) else [e]
            for x in termini:
                if e_rv(x):
                    out.append(x.args[0])
        return out

    @staticmethod
    def _esce(corpo):
        for s in corpo:
            if isinstance(s, _USCITE):
                return True
            if (isinstance(s, ast.Expr) and isinstance(s.value, ast.Call)
                    and isinstance(s.value.func, ast.Name) and s.value.func.id == "abort"):
                return True
        return False

    def _riassegnato(self, x, dopo, prima, scope):
        if not isinstance(x, ast.Name):
            return False
        for n in self._scope_nodi(scope):
            if (isinstance(n, (ast.Assign, ast.AugAssign, ast.AnnAssign)) and dopo < n.lineno < prima):
                bersagli = n.targets if isinstance(n, ast.Assign) else [n.target]
                if any(isinstance(t, ast.Name) and t.id == x.id for t in bersagli):
                    return True
        return False

    def valori_controllati(self, chiamata):
        out = set()
        linea = self.stmt_di(chiamata).lineno
        scope = self.funzione(chiamata)
        # query dentro «if ... and ricetta_visibile(X)» (nel corpo, non nell'else)
        cur = chiamata
        while cur in self.padre:
            p = self.padre[cur]
            if isinstance(p, ast.If) and any(x is cur for x in p.body):
                for x in self._rv(p.test, negato=False):
                    if not self._riassegnato(x, p.lineno, linea, scope):
                        out.add(_norm(x))
            cur = p
        # «if not ricetta_visibile(X): return ...» prima della query, in un blocco che la contiene
        antenati = self.blocchi_antenati(chiamata)
        for n in self._scope_nodi(scope):
            if (isinstance(n, ast.If) and n.lineno < linea and self._blocco(n) in antenati
                    and self._esce(n.body)):
                for x in self._rv(n.test, negato=True):
                    if not self._riassegnato(x, n.lineno, linea, scope):
                        out.add(_norm(x))
        return out

    # ------------------------------------------------------------------ analisi
    def _protetta_da_filtro(self, testo, escl):
        """(a): sql_escludi sull'id di ogni istanza di ricette, nella WHERE, senza OR."""
        st = struttura(testo)
        if st is None:
            return False, "testo SQL non analizzabile (parentesi, apici o commenti)"
        if not escl:
            return False, "nessun sql_escludi"
        if len(st["filtri"]) != len(escl):
            return False, "marcatori del filtro non allineati"
        if st["ignoto"]:
            return False, "pezzo di SQL non ricostruibile fuori da parentesi"
        if st["or"]:
            return False, "OR fuori da parentesi: il filtro non vale per tutta la WHERE"
        coperte = set()
        for (conta, colonna), nella_where in zip(escl, st["filtri"]):
            if conta and nella_where:
                coperte |= _copre(colonna, st)
        mancanti = [i for i in st["istanze"] if i not in coperte]
        if mancanti:
            return False, "istanze di ricette senza filtro: " + ", ".join(mancanti)
        return True, "sql_escludi"

    def _protetta_da_controllo(self, n):
        """(b): il parametro legato al segnaposto della condizione sull'id è controllato."""
        if len(n.args) < 2:
            return False, "nessun parametro"
        testo = self.testo_esatto(n.args[0], n)
        if testo is None:
            return False, "testo SQL non ricostruibile con certezza: segnaposti non contabili"
        st = struttura(testo)
        if st is None:
            return False, "testo SQL non analizzabile"
        pulito = st["testo"].replace("%%", "")
        if "%(" in pulito:
            return False, "segnaposti con nome: corrispondenza non determinabile"
        for m in RE_LETTERALE.finditer(testo.replace("%%", "")):
            if RE_SEGNAPOSTO.search(m.group()):
                return False, "segnaposto dentro un letterale: corrispondenza non determinabile"
        segnaposti = [m.start() for m in RE_SEGNAPOSTO.finditer(pulito)]
        if len({pulito[i] for i in segnaposti}) > 1:
            return False, "segnaposti misti %s e ?"
        if len(st["istanze"]) != 1 or (st["una_tabella"] is False and st["istanze"] == ["ricette"]):
            return False, "più tabelle o sottoquery: id non attribuibile con certezza"
        if st["or_ovunque"]:
            return False, "OR nella query: la ricerca per id non limita il risultato"
        parametri = n.args[1]
        if not isinstance(parametri, (ast.Tuple, ast.List)) or any(isinstance(x, ast.Starred) for x in parametri.elts):
            return False, "parametri non scritti come tupla/lista: corrispondenza non determinabile"
        if len(parametri.elts) != len(segnaposti):
            return False, "numero di parametri diverso dal numero di segnaposti"
        prof = _profondita(pulito)
        condizioni = []
        for m in RE_ID_COND.finditer(pulito):
            alias = m.group(1)
            if alias is None and not st["una_tabella"]:
                continue
            if alias is not None and alias not in st["istanze"]:
                continue
            if prof is None or prof[m.start()] != 0 or _clausola_a(pulito, prof, m.start()) != "WHERE":
                continue
            if re.search(r"\bNOT\s*\(?\s*$", pulito[:m.start()], re.I):
                continue
            condizioni.append(segnaposti.index(m.start(2)))
        if not condizioni:
            return False, "nessuna condizione sull'id della ricetta nella WHERE"
        controllati = self.valori_controllati(n)
        for i in condizioni:
            if _norm(parametri.elts[i]) not in controllati:
                return False, f"parametro del segnaposto {i + 1} non controllato con ricetta_visibile"
        return True, "ricetta_visibile"

    def query(self):
        risultati = []
        for n in ast.walk(self.albero):
            if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr in _ESECUTORI and n.args):
                continue
            testo, escl = self.risolvi(n.args[0], n, True)
            sql = " ".join(testo)
            if not RE_RICETTE_TABELLA.search(sql):
                continue
            protetta, come = self._protetta_da_filtro(sql, escl)
            perche = "" if protetta else come
            if not protetta:
                protetta, come = self._protetta_da_controllo(n)
                if not protetta:
                    perche = perche + " / " + come
            risultati.append({"funzione": self.nome_funzione(n), "riga": n.lineno,
                              "sql": re.sub(r"\s+", " ", sql).strip(), "protetta": protetta,
                              "come": come if protetta else "", "perche": "" if protetta else perche})
        return risultati

    def stringhe_orfane(self):
        """Stringhe con FROM/JOIN ricette non raggiunte da nessuna execute (docstring escluse)."""
        out = []
        for n in ast.walk(self.albero):
            if id(n) in self.visitati:
                continue
            if isinstance(n, ast.Constant) and isinstance(n.value, str):
                testo = n.value
            elif isinstance(n, ast.JoinedStr):
                testo = " ".join(str(v.value) for v in n.values if isinstance(v, ast.Constant))
            else:
                continue
            if not RE_RICETTE.search(testo):
                continue
            p = self.padre.get(n)
            if isinstance(p, ast.Expr):  # docstring o stringa isolata: non è una query
                continue
            if isinstance(p, ast.JoinedStr) and id(p) in self.visitati:
                continue
            out.append({"funzione": self.nome_funzione(n), "riga": n.lineno,
                        "testo": re.sub(r"\s+", " ", testo).strip()[:120]})
        return out


def analizza_sorgente(src):
    """(query su ricette con esito, stringhe SQL su ricette non raggiunte da una execute)."""
    a = _Analisi(src)
    q = a.query()
    return q, a.stringhe_orfane()
