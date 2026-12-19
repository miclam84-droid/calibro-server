# generatore_file.py — genera PDF / Excel / Word da contenuto STRUTTURATO.
#
# Principio di onestà (vale per il chiamante, non per questo modulo):
#   questo modulo rende fedelmente ciò che riceve. I NUMERI (es. food cost) devono
#   arrivare già veri (dal listino) o etichettati come stima con la fonte: il modulo
#   non inventa nulla, impagina soltanto. La colonna/provenienza la mette il chiamante.
#
# Modello di contenuto (unificato per PDF e Word) = lista di BLOCCHI:
#   {"tipo": "h1"|"h2"|"p",     "testo": "..."}
#   {"tipo": "tabella", "intestazioni": ["A","B"], "righe": [["1","2"], ...], "nota": "..."}
# Per Excel = lista di FOGLI:
#   {"nome": "Ricette", "intestazioni": [...], "righe": [[...], ...]}

import io
import re
from datetime import datetime

MAX_RIGHE = 5000          # guardia anti-abuso
MAX_BLOCCHI = 400


def _oggi():
    return datetime.now().strftime("%d/%m/%Y")


# ───────────────────────── EXCEL (openpyxl) ─────────────────────────
# Q5 (approvato dal revisore 16/12, corretto secondo il revisore 17/12).
# Il modello manda ogni cella come STRINGA ('50', '14,00', '0,020 €'). Qui:
#   1. le stringhe che sono numeri (virgola decimale italiana, €, %, spazi)
#      diventano numeri veri con formato di visualizzazione; il testo resta testo.
#      '1.500' / '1,500' (un solo separatore + 3 cifre) sono AMBIGUI: diventano
#      numero solo se la stessa colonna mostra la convenzione senza dubbi,
#      altrimenti restano testo e sono segnalati;
#   2. se le colonne sono riconoscibili SENZA AMBIGUITA' (dose, formato, prezzo
#      confezione, costo €/ml, costo porzione, prezzo di vendita, food cost %,
#      margine, righe "Totale") si scrivono FORMULE che ricalcolano;
#   3. un riepilogo su un foglio successivo si aggancia con formule al foglio
#      di dettaglio (cella del totale o SUMIF).
# Regola (revisore 17/12): MAI correggere in silenzio un valore del modello.
# Per ogni riga: valori coerenti con la formula (a meno degli arrotondamenti) =
# formula; valori NON coerenti = resta il valore del modello, senza formula,
# segnalato (giallo + commento + colonna «Controllo»). Valori senza i dati per
# controllarli = «non verificabili» (grigio). Sotto la tabella una legenda conta
# i tre tipi e dice che i totali includono anche le righe segnalate.

_HDR_TESTO = re.compile(
    r"\b(codice|cod|ean|sku|lotto|telefono|tel|cell|cap|p\.?\s?iva|partita iva|iban|id|"
    r"matricola|barcode)\b", re.I)
_RE_TOTALE = re.compile(r"^\s*(sub\s*)?tot(ale|\.)?\b", re.I)
# un solo separatore (punto o virgola) seguito da esattamente 3 cifre, senza zero
# iniziale: '1.500' = 1500 (italiano) oppure 1,5 (inglese). Da solo non si decide.
_RE_AMBIGUO = re.compile(r"[1-9]\d{0,2}[.,]\d{3}")

GIALLO = "FFFFF2CC"       # da verificare
GRIGIO = "FFEDEDED"       # non verificabile


def _scomponi(x):
    """Stringa -> (nucleo di cifre e separatori, negativo, euro, percento) o None."""
    if isinstance(x, bool) or x is None or isinstance(x, (int, float)):
        return None
    s = str(x).strip()
    if not s or len(s) > 32:
        return None
    euro = False
    if "€" in s:
        euro = True; s = s.replace("€", "")
    su = s.strip().upper()
    if su.startswith("EUR ") or su.endswith(" EUR"):
        euro = True; s = su.replace("EUR", "")
    s = s.strip()
    pct = s.endswith("%")
    if pct:
        s = s[:-1]
    s = re.sub(r"[\s\u00a0\u202f]", "", s)
    neg = False
    if s[:1] in ("-", "+", "\u2212"):
        neg = s[:1] != "+"; s = s[1:]
    if not s or not re.fullmatch(r"\d[\d.,]*", s) or s[-1] in ".,":
        return None
    return s, neg, euro, pct


def _gruppi_migliaia(t, sep):
    parti = t.split(sep)
    return 1 <= len(parti[0]) <= 3 and all(len(p) == 3 for p in parti[1:])


def _indizio(x):
    """Convenzione che la cella mostra SENZA dubbi: 'it' (virgola decimale, punto
    delle migliaia), 'en' (il contrario) o None."""
    p = _scomponi(x)
    if not p:
        return None
    s = p[0]
    nd, nc = s.count("."), s.count(",")
    ind = None
    if nd and nc:
        ind = "it" if s.rfind(",") > s.rfind(".") else "en"
    elif nc == 1 or nd == 1:
        sep = "," if nc else "."
        if not _RE_AMBIGUO.fullmatch(s):
            ind = "it" if sep == "," else "en"            # '0,80' / '14,00' -> it; '0.80' -> en
    elif nd >= 2 and _gruppi_migliaia(s, "."):
        ind = "it"                                          # '1.500.000'
    elif nc >= 2 and _gruppi_migliaia(s, ","):
        ind = "en"                                          # '1,500,000'
    if ind and _a_numero(x, ind) is None:
        return None
    return ind


def _e_ambiguo(x):
    p = _scomponi(x)
    return bool(p) and bool(_RE_AMBIGUO.fullmatch(p[0]))


def _a_numero(x, convenzione=None):
    """Ritorna (valore, decimali, euro, percento) se x e' chiaramente un numero,
    altrimenti None. Accetta virgola decimale italiana, punto delle migliaia,
    simbolo €, 'EUR', %, spazi. Codici con zeri iniziali o lunghissimi = testo.
    '1.500' e '1,500' sono ambigui: numero solo se `convenzione` ('it'/'en',
    ricavata dalla colonna) lo decide; senza convenzione = None (resta testo)."""
    if isinstance(x, bool) or x is None:
        return None
    if isinstance(x, (int, float)):
        if x != x or x in (float("inf"), float("-inf")):
            return None
        dec = 0 if float(x).is_integer() else min(len(repr(float(x)).split(".")[-1]), 6)
        return float(x), dec, False, False
    p = _scomponi(x)
    if not p:
        return None
    s, neg, euro, pct = p
    nd, nc = s.count("."), s.count(",")

    if _RE_AMBIGUO.fullmatch(s):
        if convenzione not in ("it", "en"):
            return None
        sep = s[-4]
        dec_sep = "," if convenzione == "it" else "."
        a, b = s.split(sep)
        intero, frac = (a, b) if sep == dec_sep else (a + b, "")
    elif nd and nc:
        dsep = "," if s.rfind(",") > s.rfind(".") else "."
        msep = "." if dsep == "," else ","
        if s.count(dsep) != 1:
            return None
        intero, frac = s.split(dsep)
        if not _gruppi_migliaia(intero, msep):
            return None
        intero = intero.replace(msep, "")
    elif nc or nd:
        sep = "," if nc else "."
        if nc and nd:
            return None
        if s.count(sep) == 1:
            intero, frac = s.split(sep)                    # '14,00', '0,020', '1.50', '0.020'
        elif _gruppi_migliaia(s, sep):
            intero, frac = s.replace(sep, ""), ""          # '1.500.000'
        else:
            return None
    else:
        intero, frac = s, ""
    if len(intero) > 1 and intero.startswith("0"):
        return None                       # '007', '0123': codici, restano testo
    if not frac and len(intero) >= 12:
        return None                       # barcode, telefoni
    val = float(intero + ("." + frac if frac else ""))
    if neg:
        val = -val
    dec = len(frac)
    if pct:
        val = val / 100.0
    return val, dec, euro, pct


def _analizza_intestazione(h):
    """(ruolo, ruoli_in_conflitto). Se il nome combacia con due ruoli diversi
    (es. 'Prezzo vendita / acquisto', 'Costo €/ml o €/l', 'Quantità confezione')
    il ruolo e' None e il secondo elemento li elenca: niente formule su quella colonna."""
    h = re.sub(r"\s+", " ", str(h or "").lower().replace("_", " ")).strip()
    if not h:
        return None, set()
    fc = ("%" in h or "incidenza" in h) and re.search(r"food|cost|incidenza|\bfc\b", h)
    m = "margine" in h
    if fc and m:
        return None, {"FC", "M"}
    if fc:
        return "FC", set()            # il food cost nomina costo e vendita per definizione
    if m:
        return (None, set()) if "%" in h else ("M", set())
    forti = set()
    if "vendita" in h or re.search(r"prezzo (in )?(carta|men[uù]|al pubblico|cliente)", h):
        forti.add("V")
    if re.search(r"(€|eur|costo|prezzo)\s*(/|al|per)\s*(ml|cl|g|gr|grammo)\b", h) or "unitari" in h:
        forti.add("U")
    if re.search(r"(€|eur|costo|prezzo)\s*(/|al|per)\s*(kg|chilo)\b|prezzo\s*kg|€\s*kg", h):
        forti.add("PKG")
    if re.search(r"(€|eur|costo|prezzo)\s*(/|al|per)\s*(l|lt|litro)\b", h):
        forti.add("PL")
    if (re.search(r"prezzo|costo", h) and re.search(
            r"bottiglia|confezione|formato|acquisto|listino|pacco|cartone|fornitore", h)
            and not forti & {"U", "PKG", "PL"}):
        forti.add("P")                 # 'Prezzo acquisto €/kg' resta €/kg
    if (re.search(r"formato|confezione|bottiglia|pezzatura|contenuto", h)
            and not re.search(r"prezzo|costo|€|\beur", h)):
        forti.add("F")
    if re.search(r"\bdose|quantit|\bq\.?\s?t[aà]\b|grammatura|\bgrammi\b|\bpeso\b", h):
        forti.add("D")
    if len(forti) > 1:
        return None, forti
    if forti:
        return forti.pop(), set()
    if "cost" in h:
        return "C", set()
    if "prezzo" in h:
        return "P", set()
    return None, set()


def _ruolo(h):
    """Ruolo di una colonna dal suo nome (None = sconosciuto o ambiguo)."""
    return _analizza_intestazione(h)[0]


# formule di riga: ruolo bersaglio -> candidati (ruoli richiesti, calcolo, modello)
_CANDIDATI_RIGA = [
    ("U", [(("P", "F"), lambda v: v["P"] / v["F"], "{P}/{F}")]),
    ("C", [(("D", "U"), lambda v: v["D"] * v["U"], "{D}*{U}"),
           (("D", "P", "F"), lambda v: v["D"] * v["P"] / v["F"], "{D}*{P}/{F}"),
           (("D", "PKG"), lambda v: v["D"] * v["PKG"] / 1000, "{D}*{PKG}/1000"),
           (("D", "PL"), lambda v: v["D"] * v["PL"] / 1000, "{D}*{PL}/1000")]),
    ("FC", [(("C", "V"), lambda v: v["C"] / v["V"], "{C}/{V}")]),
    ("M", [(("V", "C"), lambda v: v["V"] - v["C"], "{V}-{C}")]),
]
_DIVISORI = {"U": ("F",), "C": ("F",), "FC": ("V",)}


def _vicino(calc, atteso, dec):
    """Il valore calcolato ritrova quello scritto dal modello, a meno di arrotondamenti?"""
    tol = max(0.6 * 10 ** (-max(dec, 0)), 0.03 * abs(atteso), 1e-9)
    return abs(calc - atteso) <= tol


def _dec_eff(cella):
    # le percentuali sono frazioni: '13%' ha 0 decimali mostrati ma vale 0,13
    return cella["dec"] + (2 if cella["pct"] else 0)


def _fmt_it(v, dec=None, esatto=False):
    """Numero in forma italiana per i messaggi (1.500 / 0,90 / 0,1875).
    esatto=True: senza separatore delle migliaia e senza zeri aggiunti (1500 / 1,5)."""
    if dec is None:
        cifre = 0 if float(v).is_integer() else len(f"{v:.6f}".rstrip("0").split(".")[1])
        dec = cifre if esatto else (0 if not cifre else min(max(cifre, 2), 6))
    s = f"{v:.{dec}f}" if esatto else f"{v:,.{dec}f}"
    return s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def _rif_foglio(nome):
    return "'" + str(nome).replace("'", "''") + "'"


def _nuova_cella(v, dec=0, euro=False, pct=False):
    return {"v": v, "v0": v, "f": None, "dec": dec, "euro": euro, "pct": pct,
            "stato": None, "nota": None, "dip": {}}


class _Foglio:
    """Griglia di lavoro: ogni cella e' un dict.
    v = numero (float) o testo (str) o None; v0 = valore originale del modello;
    f = formula (senza '=') o None;
    stato = None | 'verifica' (valore del modello non coerente col calcolo) |
            'ambiguo' (numero ambiguo lasciato come testo) |
            'nonver' (valore del modello senza i dati per controllarlo);
    dip = valori segnalati da cui dipende una formula {(foglio, r, c): tipo}."""

    def __init__(self, nome, intest, righe):
        from openpyxl.utils import get_column_letter
        self.nome = nome
        self.intest = intest
        self.ncol = max([len(intest)] + [len(r) for r in righe] + [1])
        self.off = 2 if intest else 1                      # riga Excel della prima riga dati
        self.lett = [get_column_letter(c + 1) for c in range(self.ncol + 1)]
        # ruoli: una colonna per ruolo e intestazioni non ambigue (revisore 17/12, punto 4)
        self.ruoli, self.ambigue = {}, {}
        candidati, in_conflitto = {}, set()
        for c, h in enumerate(intest):
            r, conflitto = _analizza_intestazione(h)
            if conflitto:
                self.ambigue[c] = h
                in_conflitto |= conflitto
            elif r:
                candidati.setdefault(r, []).append(c)
        for r, cols in candidati.items():
            if len(cols) > 1 or r in in_conflitto:
                for c in cols:
                    self.ambigue[c] = intest[c]
            else:
                self.ruoli[r] = cols[0]
        protette = {c for c, h in enumerate(intest) if _HDR_TESTO.search(str(h))}
        euro_col = {c for c, h in enumerate(intest)
                    if "€" in str(h) or (_ruolo(h) in ("U", "PKG", "PL", "P", "C", "V", "M")
                                         and "%" not in str(h))}
        # convenzione per colonna (punto 3): decide solo se e' una e senza dubbi
        conv = {}
        for c in range(self.ncol):
            if c in protette:
                continue
            ind = {_indizio(r[c]) for r in righe if c < len(r)} - {None}
            conv[c] = ind.pop() if len(ind) == 1 else None
        self.celle = []
        for riga in righe:
            out = []
            for c in range(self.ncol):
                raw = riga[c] if c < len(riga) else None
                n = None if c in protette else _a_numero(raw, conv.get(c))
                if n:
                    v, dec, eu, pc = n
                    out.append(_nuova_cella(v, dec, eu or (c in euro_col and not pc), pc))
                else:
                    t = "" if raw is None else str(raw).strip()
                    x = _nuova_cella(t or None)
                    if c not in protette and _e_ambiguo(raw):
                        it, en = _a_numero(raw, "it")[0], _a_numero(raw, "en")[0]
                        x["stato"] = "ambiguo"
                        x["nota"] = (f"«{t}» è ambiguo: può voler dire {_fmt_it(it, esatto=True)} oppure {_fmt_it(en, esatto=True)}. "
                                     "Lasciato come testo (non entra nei calcoli): da controllare.")
                    out.append(x)
            self.celle.append(out)
        self.totali = [i for i, r in enumerate(self.celle)
                       if any(isinstance(x["v"], str) and _RE_TOTALE.match(x["v"]) for x in r)]

    def num(self, r, c):
        if c is None or c >= self.ncol:
            return None
        v = self.celle[r][c]["v"]
        return v if isinstance(v, float) else None

    def ref(self, r, c, assoluto=False):
        if assoluto:
            return f"${self.lett[c]}${r + self.off}"
        return f"{self.lett[c]}{r + self.off}"

    def nome_col(self, c):
        return self.intest[c] if c < len(self.intest) and self.intest[c] else f"colonna {self.lett[c]}"

    def segnali(self, r, c):
        """Valori segnalati da cui dipende la cella (lei compresa)."""
        x = self.celle[r][c]
        d = dict(x["dip"])
        if x["stato"]:
            d[(self.nome, r, c)] = "nonver" if x["stato"] == "nonver" else "verifica"
        return d

    def vuota(self, r):
        return all(x["v"] is None for x in self.celle[r])

    def gruppo(self, t):
        """Righe del gruppo chiuso dalla riga totale t (dopo il totale o la riga vuota precedente)."""
        i = t - 1
        while i >= 0 and i not in self.totali and not self.vuota(i):
            i -= 1
        return list(range(i + 1, t))

    def etichette_totale(self, t):
        """Nomi a cui la riga totale t si riferisce (es. 'gin tonic')."""
        et = set()
        for x in self.celle[t]:
            if isinstance(x["v"], str):
                s = _RE_TOTALE.sub("", x["v"]).strip(" :-–")
                s = re.sub(r"^(di|del|della|dello|per)\s+", "", s, flags=re.I).strip()
                if s:
                    et.add(_norm(s))
        g = self.gruppo(t)
        for c in range(self.ncol):
            vals = {_norm(self.celle[r][c]["v"]) for r in g if isinstance(self.celle[r][c]["v"], str)}
            if len(vals) == 1 and g and all(isinstance(self.celle[r][c]["v"], str) for r in g):
                et |= vals
        if g and all(self.num(g[0], c) is None for c in range(self.ncol)):
            et |= {_norm(x["v"]) for x in self.celle[g[0]] if isinstance(x["v"], str)}
        return et


def _norm(s):
    return re.sub(r"\s+", " ", str(s or "")).strip().lower()


def _descrivi(F, richiesti, modello):
    t = modello.replace("*", " × ").replace("/", " ÷ ").replace("-", " − ")
    return t.format(**{k: F.nome_col(F.ruoli[k]) for k in richiesti})


def _formule_riga(F):
    """Per ogni riga: coerente col calcolo = formula; non coerente = resta il valore
    del modello, segnalato; senza dati per il calcolo = non verificabile.
    Nessuna soglia sul numero di righe sbagliate (revisore 17/12, punto 1)."""
    for bersaglio, candidati in _CANDIDATI_RIGA:
        tc = F.ruoli.get(bersaglio)
        if tc is None:
            continue
        usabili = [cd for cd in candidati if all(F.ruoli.get(k) is not None for k in cd[0])]
        if not usabili:
            continue

        def _valuta(cd):
            richiesti, calcolo, _ = cd
            esiti = {}
            for r in range(len(F.celle)):
                cella = F.celle[r][tc]
                if cella["f"] or cella["stato"] or F.num(r, tc) is None:
                    continue
                vals = {k: F.num(r, F.ruoli[k]) for k in richiesti}
                if any(v is None for v in vals.values()):
                    continue
                if any(vals[k] == 0 for k in _DIVISORI.get(bersaglio, ()) if k in vals):
                    continue
                calc = calcolo(vals)
                esiti[r] = (calc, _vicino(calc, F.num(r, tc), _dec_eff(cella)))
            return esiti

        valutati = [(cd, _valuta(cd)) for cd in usabili]
        # la formula della colonna: quella che torna sul maggior numero di righe
        # (a parita', l'ordine della lista); se nessuna torna, la prima applicabile
        cd, esiti = max(valutati, key=lambda e: sum(ok for _, ok in e[1].values()))
        if not any(ok for _, ok in esiti.values()):
            cd, esiti = next(((c, e) for c, e in valutati if e), valutati[0])
        richiesti, _, modello = cd
        descr = _descrivi(F, richiesti, modello)
        for r in range(len(F.celle)):
            cella = F.celle[r][tc]
            if cella["f"] or cella["stato"] or F.num(r, tc) is None:
                continue
            if r in esiti:
                calc, ok = esiti[r]
                if ok:
                    cella["v"] = calc
                    cella["f"] = modello.format(**{k: F.ref(r, F.ruoli[k]) for k in richiesti})
                    for k in richiesti:
                        cella["dip"].update(F.segnali(r, F.ruoli[k]))
                else:
                    cella["stato"] = "verifica"
                    cella["nota"] = (f"Valore scritto dal modello ({_fmt_it(cella['v'])}) non coerente con "
                                     f"{descr} = {_fmt_it(calc)}: da controllare. Non è stato corretto.")
            elif r not in F.totali:        # i totali li giudica _formule_totali
                cella["stato"] = "nonver"
                cella["nota"] = (f"Valore scritto dal modello: mancano i dati per controllarlo "
                                 f"({descr}). Non verificabile.")


def _formule_totali(F):
    non_sommabili = {F.ruoli.get(k) for k in ("U", "FC", "F", "P", "PKG", "PL")} - {None}
    non_sommabili |= set(F.ambigue)
    for t in F.totali:
        g = F.gruppo(t)
        precedenti = [x for x in F.totali if x < t]
        for c in range(F.ncol):
            cella = F.celle[t][c]
            atteso = F.num(t, c)
            if atteso is None or cella["f"] or cella["stato"] or c in non_sommabili:
                continue
            numeri_g = [F.num(r, c) for r in g if F.num(r, c) is not None]
            if numeri_g and _vicino(sum(numeri_g), atteso, max(cella["dec"], 2)):
                cella["v"] = sum(numeri_g)
                cella["f"] = f"SUM({F.ref(g[0], c)}:{F.ref(g[-1], c)})"
                for r in g:
                    cella["dip"].update(F.segnali(r, c))
                continue
            numeri_t = [(p, F.num(p, c)) for p in precedenti if F.num(p, c) is not None]
            if len(numeri_t) >= 2 and _vicino(sum(v for _, v in numeri_t), atteso, max(cella["dec"], 2)):
                cella["v"] = sum(v for _, v in numeri_t)
                cella["f"] = "SUM(" + ",".join(F.ref(p, c) for p, _ in numeri_t) + ")"
                for p, _ in numeri_t:
                    cella["dip"].update(F.segnali(p, c))
                continue
            if numeri_g:
                cella["stato"] = "verifica"
                cella["nota"] = (f"Totale scritto dal modello ({_fmt_it(atteso)}) non coerente con la somma "
                                 f"delle righe sopra ({_fmt_it(sum(numeri_g))}): da controllare. "
                                 "Non è stato corretto.")


def _formule_incrociate(F, precedenti):
    """Riepilogo: la colonna costo di questo foglio si aggancia al foglio di dettaglio."""
    tc = F.ruoli.get("C")
    if tc is None:
        return
    for r in range(len(F.celle)):
        atteso = F.num(r, tc)
        cella = F.celle[r][tc]
        if atteso is None or cella["f"] or cella["stato"] or r in F.totali:
            continue
        lab_c = next((c for c in range(F.ncol) if isinstance(F.celle[r][c]["v"], str)), None)
        if lab_c is None:
            continue
        lab = _norm(F.celle[r][lab_c]["v"])
        trovato, discorde = None, None
        for S in precedenti:
            sc = S.ruoli.get("C")
            if sc is None:
                continue
            # 1) la riga "Totale <drink>" del foglio di dettaglio
            for t in S.totali:
                v = S.num(t, sc)
                if v is None or lab not in S.etichette_totale(t):
                    continue
                if _vicino(v, atteso, max(cella["dec"], 2)):
                    trovato = (v, f"{_rif_foglio(S.nome)}!{S.ref(t, sc)}", S.segnali(t, sc))
                    break
                discorde = discorde or f"{S.nome}!{S.ref(t, sc)} ({_fmt_it(v, 2)})"
            if trovato:
                break
            # 2) SUMIF sulla colonna in cui compare il nome (niente caratteri jolly)
            if re.search(r"[*?~]", lab) or not S.celle:
                continue
            for k in range(S.ncol):
                chiavi = [_norm(S.celle[i][k]["v"]) if isinstance(S.celle[i][k]["v"], str) else None
                          for i in range(len(S.celle))]
                if lab not in chiavi:
                    continue
                righe_lab = [i for i in range(len(S.celle)) if chiavi[i] == lab]
                somma = sum(S.num(i, sc) or 0.0 for i in righe_lab)
                if _vicino(somma, atteso, max(cella["dec"], 2)):
                    ult = len(S.celle) - 1
                    dip = {}
                    for i in righe_lab:
                        dip.update(S.segnali(i, sc))
                    trovato = (somma, f"SUMIF({_rif_foglio(S.nome)}!{S.ref(0, k, True)}:{S.ref(ult, k, True)},"
                                      f"{F.ref(r, lab_c)},"
                                      f"{_rif_foglio(S.nome)}!{S.ref(0, sc, True)}:{S.ref(ult, sc, True)})", dip)
                    break
            if trovato:
                break
        if trovato:
            cella["v"], cella["f"], cella["dip"] = trovato
        elif discorde:
            cella["stato"] = "verifica"
            cella["nota"] = (f"Valore scritto dal modello ({_fmt_it(atteso)}) non coerente con il totale "
                             f"del foglio di dettaglio {discorde}: da controllare. Non è stato corretto.")


def _conteggi(F):
    n = {"calc": 0, "calc_dip": 0, "verifica": 0, "nonver": 0}
    for riga in F.celle:
        for x in riga:
            if x["f"]:
                n["calc"] += 1
                n["calc_dip"] += bool(x["dip"])
            elif x["stato"] in ("verifica", "ambiguo"):
                n["verifica"] += 1
            elif x["stato"] == "nonver":
                n["nonver"] += 1
    return n


def _plurale(n, uno, molti):
    return f"{n} {uno if n == 1 else molti}"


def _controllo_riga(F, r):
    """Testo della colonna «Controllo» per la riga r (None = nulla da dire)."""
    riga = F.celle[r]
    ver = [c for c, x in enumerate(riga) if x["stato"] in ("verifica", "ambiguo")]
    if ver:
        return "da verificare: " + ", ".join(F.nome_col(c) for c in ver)
    nv = [c for c, x in enumerate(riga) if x["stato"] == "nonver"]
    if nv:
        return "non verificabile: " + ", ".join(F.nome_col(c) for c in nv)
    dip = {}
    for x in riga:
        if x["f"]:
            dip.update(x["dip"])
    nver = sum(1 for k in dip.values() if k == "verifica")
    nnv = sum(1 for k in dip.values() if k == "nonver")
    parti = []
    if nver:
        parti.append(_plurale(nver, "valore da verificare", "valori da verificare"))
    if nnv:
        parti.append(_plurale(nnv, "valore non verificabile", "valori non verificabili"))
    if parti:
        return "calcolato, ma include " + " e ".join(parti)
    if any(x["f"] for x in riga):
        return "ok: calcolato con formula"
    return None


def _nota_formula(x):
    nver = sum(1 for k in x["dip"].values() if k == "verifica")
    nnv = sum(1 for k in x["dip"].values() if k == "nonver")
    if not (nver or nnv):
        return None
    parti = []
    if nver:
        parti.append(_plurale(nver, "valore da verificare (in giallo)", "valori da verificare (in giallo)"))
    if nnv:
        parti.append(_plurale(nnv, "valore non verificabile (in grigio)", "valori non verificabili (in grigio)"))
    return ("Calcolato con formula, ma include " + " e ".join(parti) +
            ": il risultato vale quanto quei valori.")


def _righe_legenda(F, n):
    righe = [
        "Legenda controlli",
        f"Calcolati con formula: {n['calc']} (si aggiornano se cambi dosi, formati o prezzi"
        + (f"; {n['calc_dip']} di questi includono valori in giallo o grigio, anche di altri fogli: "
           "vedi colonna Controllo)" if n["calc_dip"] else ")"),
        f"Da verificare (giallo): {n['verifica']} (valori scritti dal modello che non tornano col "
        "calcolo, o numeri ambigui lasciati come testo; NON sono stati corretti)",
        f"Non verificabili (grigio): {n['nonver']} (valori scritti dal modello senza i dati per "
        "controllarli, es. guarnizione senza dose)",
        "Gli altri numeri (dosi, formati, prezzi) sono dati di partenza scritti dal modello: "
        "controllali alla fonte.",
    ]
    if any(x["f"] and x["f"].startswith("SUM") for t in F.totali for x in F.celle[t]):
        righe.append("Totali: sommano tutte le righe del gruppo, comprese quelle in giallo o grigio; "
                     "la colonna Controllo dice quando un totale le include.")
    if F.ambigue:
        righe.append("Colonne non riconosciute con certezza, lasciate senza formule: " +
                     ", ".join(f"«{h}»" for h in F.ambigue.values()))
    return righe


def _formato(cella):
    dec = min(cella["dec"], 6)
    if cella["pct"]:
        return "0" + ("." + "0" * dec if dec else "") + "%"
    if cella["euro"]:
        dec = max(dec, 2)
        return "#,##0." + "0" * dec + ' "€"'
    if dec == 0:
        return "General"
    return "#,##0." + "0" * dec


def _testo_mostrato(cella):
    v = cella["v"]
    if v is None:
        return ""
    if isinstance(v, float):
        dec = max(min(cella["dec"], 6), 2 if cella["euro"] else 0)
        return f"{v * (100 if cella['pct'] else 1):,.{dec}f}" + (" €" if cella["euro"] else "")
    return v


def _inietta_valori(dati, valori):
    """openpyxl scrive le formule senza valore in cache: le anteprime (telefono,
    visualizzatori web) mostrerebbero celle vuote. Inseriamo il valore calcolato
    qui; Excel/LibreOffice ricalcolano comunque all'apertura (fullCalcOnLoad).
    Se qualcosa non torna, si restituisce il file com'era."""
    import zipfile
    try:
        zin = zipfile.ZipFile(io.BytesIO(dati))
        out = io.BytesIO()
        with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as zout:
            for item in zin.infolist():
                b = zin.read(item.filename)
                m = re.fullmatch(r"xl/worksheets/sheet(\d+)\.xml", item.filename)
                mappa = valori.get(int(m.group(1))) if m else None
                if mappa:
                    xml = b.decode("utf-8")

                    def _sost(mt):
                        v = mappa.get(mt.group(1))
                        if v is None:
                            return mt.group(0)
                        return f'<c r="{mt.group(1)}"{mt.group(2)}><f>{mt.group(3)}</f><v>{repr(float(v))}</v></c>'
                    xml = re.sub(r'<c r="([A-Z]+\d+)"([^>]*)><f>(.*?)</f>(?:<v\s*/>|<v></v>)?</c>', _sost, xml)
                    b = xml.encode("utf-8")
                zout.writestr(item, b)
        return out.getvalue()
    except Exception:
        return dati


def genera_excel(titolo, fogli):
    from openpyxl import Workbook
    from openpyxl.comments import Comment
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    wb = Workbook()
    wb.remove(wb.active)
    intest_fill = PatternFill("solid", fgColor="9E4D1C")   # rame
    intest_font = Font(bold=True, color="FFFFFF")
    bordo = Border(*[Side(style="thin", color="DEDED4")] * 4)
    fill_stato = {"verifica": PatternFill("solid", fgColor=GIALLO),
                  "ambiguo": PatternFill("solid", fgColor=GIALLO),
                  "nonver": PatternFill("solid", fgColor=GRIGIO)}

    def _commento(testo):
        cm = Comment(testo, "Matter")
        cm.width, cm.height = 260, 110
        return cm

    fogli = (fogli or [])[:12]
    if not fogli:
        fogli = [{"nome": "Foglio", "intestazioni": [], "righe": []}]
    lavorati, nomi_usati, valori_cache = [], set(), {}
    for i, f in enumerate(fogli):
        nome = (str(f.get("nome") or f"Foglio {i+1}"))[:31] or f"Foglio {i+1}"
        nome = re.sub(r"[\[\]:*?/\\]", "-", nome)
        if nome.lower() in nomi_usati:
            nome = f"{nome[:27]} ({i+1})"
        nomi_usati.add(nome.lower())
        intest = [str(x) for x in (f.get("intestazioni") or [])]
        righe = [list(r) if isinstance(r, (list, tuple)) else [r]
                 for r in (f.get("righe") or [])[:MAX_RIGHE]]
        F = _Foglio(nome, intest, righe)
        try:
            if lavorati:
                _formule_incrociate(F, lavorati)
            _formule_riga(F)
            _formule_totali(F)
            _formule_riga(F)          # food cost / margine delle righe totale
        except Exception:
            # mai perdere il file per colpa delle formule: si tengono i numeri del
            # modello (originali), restano solo le segnalazioni dei numeri ambigui
            for riga in F.celle:
                for x in riga:
                    x["f"], x["v"], x["dip"] = None, x["v0"], {}
                    if x["stato"] != "ambiguo":
                        x["stato"], x["nota"] = None, None
        lavorati.append(F)
        # stessi decimali per tutta la colonna (es. costo €/ml: 0,0200 e 0,0015)
        for c in range(F.ncol):
            nums = [riga[c] for riga in F.celle if isinstance(riga[c]["v"], float)]
            if nums:
                d = max(x["dec"] for x in nums)
                for x in nums:
                    x["dec"] = d

        n = _conteggi(F)
        con_controlli = bool(n["calc"] or n["verifica"] or n["nonver"] or F.ambigue)
        col_ctrl = F.ncol if (intest and con_controlli) else None

        ws = wb.create_sheet(title=nome)
        if intest:
            ws.append(intest + (["Controllo"] if col_ctrl is not None else []))
            for c in range(1, len(intest) + (2 if col_ctrl is not None else 1)):
                cell = ws.cell(row=1, column=c)
                cell.fill = intest_fill; cell.font = intest_font
                cell.alignment = Alignment(vertical="center")
                cell.border = bordo
        cache = {}
        testi_ctrl = {}
        for r, riga in enumerate(F.celle):
            for c, x in enumerate(riga):
                if x["v"] is None:
                    continue
                cell = ws.cell(row=r + F.off, column=c + 1)
                if x["f"]:
                    cell.value = "=" + x["f"]
                    cache[cell.coordinate] = x["v"]
                    nota = _nota_formula(x)
                    if nota:
                        cell.comment = _commento(nota)
                else:
                    cell.value = x["v"]
                if isinstance(x["v"], float):
                    cell.number_format = _formato(x)
                if r in F.totali:
                    cell.font = Font(bold=True)
                if x["stato"]:
                    cell.fill = fill_stato[x["stato"]]
                    cell.comment = _commento(x["nota"])
            if col_ctrl is not None:
                t = _controllo_riga(F, r)
                if t:
                    testi_ctrl[r] = t
                    cell = ws.cell(row=r + F.off, column=col_ctrl + 1, value=t)
                    if t.startswith("da verificare"):
                        cell.fill = fill_stato["verifica"]
                    elif t.startswith("non verificabile"):
                        cell.fill = fill_stato["nonver"]
                    if r in F.totali:
                        cell.font = Font(bold=True)
        valori_cache[len(wb.worksheets)] = cache
        # legenda sotto la tabella (visibile anche nell'anteprima del telefono)
        if con_controlli:
            prima = len(F.celle) + F.off + 1
            for k, testo in enumerate(_righe_legenda(F, n)):
                cell = ws.cell(row=prima + k, column=1, value=testo)
                if k == 0:
                    cell.font = Font(bold=True)
                elif testo.startswith("Da verificare"):
                    cell.fill = fill_stato["verifica"]
                elif testo.startswith("Non verificabili"):
                    cell.fill = fill_stato["nonver"]
        # larghezza colonne sul testo MOSTRATO (non sul testo della formula)
        for c in range(F.ncol):
            maxlen = max([10, len(intest[c]) if c < len(intest) else 0] +
                         [len(_testo_mostrato(F.celle[r][c])) for r in range(min(len(F.celle), 200))])
            ws.column_dimensions[F.lett[c]].width = min(maxlen + 2, 48)
        if col_ctrl is not None:
            maxlen = max([10] + [len(t) for t in testi_ctrl.values()])
            ws.column_dimensions[F.lett[col_ctrl]].width = min(maxlen + 2, 48)
        ws.freeze_panes = "A2" if intest else None
    wb.calculation.fullCalcOnLoad = True
    buf = io.BytesIO()
    wb.save(buf)
    dati = buf.getvalue()
    if any(valori_cache.values()):
        dati = _inietta_valori(dati, valori_cache)
    return io.BytesIO(dati)

# ───────────────────────── PDF (reportlab) ─────────────────────────
def genera_pdf(titolo, blocchi):
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.units import mm
    from reportlab.lib import colors
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.platypus import (SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle)

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=A4, topMargin=18*mm, bottomMargin=16*mm,
                            leftMargin=16*mm, rightMargin=16*mm, title=str(titolo or "Documento"))
    ss = getSampleStyleSheet()
    h1 = ParagraphStyle("h1", parent=ss["Heading1"], fontSize=18, textColor=colors.HexColor("#17150F"))
    h2 = ParagraphStyle("h2", parent=ss["Heading2"], fontSize=13, textColor=colors.HexColor("#9E4D1C"))
    p = ParagraphStyle("p", parent=ss["BodyText"], fontSize=10.5, leading=15)
    nota = ParagraphStyle("nota", parent=ss["BodyText"], fontSize=8.5, textColor=colors.HexColor("#5E5E55"))

    story = [Paragraph(str(titolo or "Documento"), h1),
             Paragraph(f"Matter Bench · {_oggi()}", nota), Spacer(1, 8)]
    for b in (blocchi or [])[:MAX_BLOCCHI]:
        t = (b.get("tipo") or "p").lower()
        if t == "h1":
            story.append(Spacer(1, 6)); story.append(Paragraph(str(b.get("testo", "")), h1))
        elif t == "h2":
            story.append(Spacer(1, 6)); story.append(Paragraph(str(b.get("testo", "")), h2))
        elif t == "tabella":
            intest = [str(x) for x in (b.get("intestazioni") or [])]
            righe = [[str("" if v is None else v) for v in r] for r in (b.get("righe") or [])[:MAX_RIGHE]]
            dati = ([intest] if intest else []) + righe
            if dati:
                tb = Table(dati, repeatRows=1 if intest else 0)
                st = [("FONTSIZE", (0, 0), (-1, -1), 9),
                      ("GRID", (0, 0), (-1, -1), 0.4, colors.HexColor("#D8D4C9")),
                      ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
                      ("TOPPADDING", (0, 0), (-1, -1), 4), ("BOTTOMPADDING", (0, 0), (-1, -1), 4)]
                if intest:
                    st += [("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#F3E7DC")),
                           ("FONTNAME", (0, 0), (-1, 0), "Helvetica-Bold")]
                tb.setStyle(TableStyle(st))
                story.append(tb)
            if b.get("nota"):
                story.append(Paragraph(str(b["nota"]), nota))
            story.append(Spacer(1, 8))
        else:
            story.append(Paragraph(str(b.get("testo", "")), p)); story.append(Spacer(1, 4))
    doc.build(story)
    buf.seek(0)
    return buf


# ───────────────────────── WORD (python-docx) ─────────────────────────
def genera_docx(titolo, blocchi):
    from docx import Document
    from docx.shared import Pt, RGBColor

    d = Document()
    d.add_heading(str(titolo or "Documento"), level=0)
    sub = d.add_paragraph(f"Matter Bench · {_oggi()}")
    sub.runs[0].font.size = Pt(9); sub.runs[0].font.color.rgb = RGBColor(0x5E, 0x5E, 0x55)
    for b in (blocchi or [])[:MAX_BLOCCHI]:
        t = (b.get("tipo") or "p").lower()
        if t == "h1":
            d.add_heading(str(b.get("testo", "")), level=1)
        elif t == "h2":
            d.add_heading(str(b.get("testo", "")), level=2)
        elif t == "tabella":
            intest = [str(x) for x in (b.get("intestazioni") or [])]
            righe = [[str("" if v is None else v) for v in r] for r in (b.get("righe") or [])[:MAX_RIGHE]]
            ncol = max([len(intest)] + [len(r) for r in righe] + [1])
            tab = d.add_table(rows=0, cols=ncol); tab.style = "Light Grid Accent 1"
            if intest:
                cells = tab.add_row().cells
                for i, h in enumerate(intest[:ncol]):
                    cells[i].text = h
            for r in righe:
                cells = tab.add_row().cells
                for i in range(ncol):
                    cells[i].text = r[i] if i < len(r) else ""
            if b.get("nota"):
                n = d.add_paragraph(str(b["nota"])); n.runs[0].font.size = Pt(8.5)
        else:
            d.add_paragraph(str(b.get("testo", "")))
    buf = io.BytesIO()
    d.save(buf); buf.seek(0)
    return buf


# ───────────────────────── dispatcher ─────────────────────────
_MIME = {
    "pdf":  ("application/pdf", "pdf"),
    "excel": ("application/vnd.openxmlformats-officedocument.spreadsheetml.sheet", "xlsx"),
    "word": ("application/vnd.openxmlformats-officedocument.wordprocessingml.document", "docx"),
}


def genera(tipo, titolo, contenuto):
    """tipo: 'pdf'|'excel'|'word'. contenuto: blocchi (pdf/word) o fogli (excel).
    Ritorna (BytesIO, mimetype, estensione)."""
    tipo = (tipo or "pdf").lower()
    if tipo in ("xlsx", "excel", "xls"):
        return genera_excel(titolo, contenuto), _MIME["excel"][0], "xlsx"
    if tipo in ("docx", "word", "doc"):
        return genera_docx(titolo, contenuto), _MIME["word"][0], "docx"
    return genera_pdf(titolo, contenuto), _MIME["pdf"][0], "pdf"
