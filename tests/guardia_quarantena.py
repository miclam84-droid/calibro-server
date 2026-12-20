"""Guardia statica della quarantena: analisi per SINGOLA query (revisore 20/12, punto B).

Per ogni chiamata .execute/.executemany del sorgente ricostruisce il testo SQL della sua
istruzione (stringhe, f-string, concatenazioni, variabili assegnate nella stessa funzione,
liste unite con join) e decide se QUELLA query legge la tabella ricette. Se sì, la query è
protetta solo se:

  (a) l'SQL di quella stessa istruzione contiene sql_escludi("id") (o "<alias>.id"): scritto
      nell'espressione passata a execute, oppure in una variabile che quella execute usa,
      assegnata UNA sola volta, con le aggiunte (+=, append, extend) fatte in un blocco che
      contiene la execute (un'aggiunta dentro un if che non contiene la query non conta;
      un sql_escludi presente in un solo ramo di un "a if c else b" non conta); oppure
  (b) la query cerca per id (WHERE id=%s / id=?) e lo STESSO valore passato come parametro è
      stato controllato con ricetta_visibile(X) prima della query: un «if not
      ricetta_visibile(X): return/raise/continue/abort» in un blocco che contiene la query, oppure
      la query sta dentro un «if ... and ricetta_visibile(X)». Un controllo su un altro id non
      conta; X non deve essere riassegnato tra il controllo e la query.

In più: ogni stringa del file che contiene FROM/JOIN ricette deve finire in una execute
riconosciuta; una stringa SQL su ricette usata in un altro modo è segnalata.

Limite, dichiarato: è un controllo STATICO EURISTICO sul codice, non un'analisi semantica
completa (non segue i valori tra funzioni diverse, né i rami condizionali oltre le regole
qui sopra). È affiancato dalle prove di comportamento (db finto, sqlite, Postgres locale) che
interrogano davvero i canali.
"""
import ast
import re

RE_RICETTE = re.compile(r"\b(FROM|JOIN)\s+ricette(?![_A-Za-z0-9])", re.I)
RE_ID_PARAM = re.compile(r"(?<![_A-Za-z0-9])(?:[A-Za-z_][A-Za-z0-9_]*\.)?id\s*=\s*(%s|\?)", re.I)
RE_COLONNA_ID = re.compile(r"(?:[A-Za-z_][A-Za-z0-9_]*\.)?id")
_ESECUTORI = {"execute", "executemany"}
_USCITE = (ast.Return, ast.Raise, ast.Continue, ast.Break)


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
                assegnazioni = [d for d in defs if d[0] == "assegna"]
                return defs, len(assegnazioni) != 1
            scope = self.funzione(scope)

    # ------------------------------------------------------------------ testo SQL
    def risolvi(self, e, chiamata, conta, visti=frozenset()):
        """Ricostruisce il testo statico dell'espressione e trova i sql_escludi.
        Restituisce (parti di testo, [(conta, colonna_id_ok)])."""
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
                    testo.append(" ".join(t) if t else " ? ")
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
            in_entrambi = any(c and ok for c, ok in s1) and any(c and ok for c, ok in s2)
            escl += [(conta and in_entrambi, ok) for _, ok in s1 + s2]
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
                ok = col is None or (isinstance(col, ast.Constant) and isinstance(col.value, str)
                                     and bool(RE_COLONNA_ID.fullmatch(col.value)))
                escl.append((conta, ok))
            elif isinstance(f, ast.Attribute) and f.attr in ("join", "format"):
                t, s = self.risolvi(f.value, chiamata, conta, visti)
                testo += t
                escl += s
                for a in e.args:
                    t, s = self.risolvi(a, chiamata, conta, visti)
                    testo += t
                    escl += s
        elif isinstance(e, ast.Name):
            chiave = (e.id, self.stmt_di(e).lineno)
            if chiave in visti:
                return testo, escl
            defs, ambigua = self.definizioni(e.id, e)
            for _tipo, valore, stmt in defs:
                conta_def = conta and not ambigua and self.domina(stmt, chiamata)
                t, s = self.risolvi(valore, chiamata, conta_def, visti | {chiave})
                testo += t
                escl += s
        return testo, escl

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
    def query(self):
        risultati = []
        for n in ast.walk(self.albero):
            if not (isinstance(n, ast.Call) and isinstance(n.func, ast.Attribute)
                    and n.func.attr in _ESECUTORI and n.args):
                continue
            testo, escl = self.risolvi(n.args[0], n, True)
            sql = " ".join(testo)
            if not RE_RICETTE.search(sql):
                continue
            protetta, come = False, ""
            if any(c and ok for c, ok in escl):
                protetta, come = True, "sql_escludi"
            elif RE_ID_PARAM.search(sql) and len(n.args) > 1:
                parametri = n.args[1]
                elems = parametri.elts if isinstance(parametri, (ast.Tuple, ast.List)) else [parametri]
                controllati = self.valori_controllati(n)
                if any(_norm(p) in controllati for p in elems):
                    protetta, come = True, "ricetta_visibile"
            risultati.append({"funzione": self.nome_funzione(n), "riga": n.lineno,
                              "sql": re.sub(r"\s+", " ", sql).strip(), "protetta": protetta, "come": come})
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
