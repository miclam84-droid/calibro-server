"""Traduzione centralizzata con cache DB. Ogni stringa italiana viene tradotta IT→EN/ES una sola
volta (via AI economica), salvata in cache_traduzioni, e riusata. Copre tutte le stringhe
utente-facing generate dal backend (calcolatori, insight, scarti, ecc.) senza duplicare il codice."""
from db import _get_conn, _release_conn
from config import DATABASE_URL
import hashlib


def _ensure_cache(cur):
    cur.execute("""CREATE TABLE IF NOT EXISTS cache_traduzioni (
        chiave TEXT PRIMARY KEY,
        testo_it TEXT NOT NULL,
        lang TEXT NOT NULL,
        traduzione TEXT NOT NULL,
        creato_il TIMESTAMP DEFAULT NOW()
    )""")


def _chiave(testo_it, lang):
    h = hashlib.sha256(f"{lang}::{testo_it}".encode("utf-8")).hexdigest()[:40]
    return h


def traduci(testo_it, lang="it"):
    """Traduce una stringa italiana nella lingua richiesta. it → ritorna com'è.
    en/es → cerca in cache, altrimenti traduce con AII e salva. Robusto: se qualcosa fallisce,
    ritorna l'italiano (mai un errore all'utente)."""
    if not testo_it or lang == "it" or lang not in ("en", "es"):
        return testo_it
    if not DATABASE_URL:
        return testo_it
    chiave = _chiave(testo_it, lang)
    conn = None
    try:
        conn = _get_conn(); cur = conn.cursor()
        _ensure_cache(cur)
        cur.execute("SELECT traduzione FROM cache_traduzioni WHERE chiave=%s", (chiave,))
        r = cur.fetchone()
        if r:
            cur.close(); _release_conn(conn)
            return r[0]
        # non in cache: traduco con AI economica
        _lingua = "inglese" if lang == "en" else "spagnolo"
        prompt = (f"Traduci in {_lingua} questo testo tecnico di ristorazione, mantenendo numeri, "
                  f"unità di misura e termini tecnici. Rispondi SOLO con la traduzione, niente altro:\n\n{testo_it}")
        try:
            from ai_gateway import route_fast
            trad = (route_fast(prompt, max_tokens=300) or "").strip()
        except Exception:
            trad = ""
        if not trad:
            cur.close(); _release_conn(conn)
            return testo_it  # fallback all'italiano
        cur.execute("INSERT INTO cache_traduzioni (chiave, testo_it, lang, traduzione) "
                    "VALUES (%s,%s,%s,%s) ON CONFLICT (chiave) DO NOTHING",
                    (chiave, testo_it, lang, trad))
        conn.commit(); cur.close(); _release_conn(conn)
        return trad
    except Exception:
        try:
            if conn: _release_conn(conn)
        except Exception:
            pass
        return testo_it


def traduci_dict(d, lang="it", campi=None):
    """Traduce i campi di stringa indicati in un dizionario (in-place safe: ritorna copia)."""
    if lang == "it" or not isinstance(d, dict):
        return d
    out = dict(d)
    for k in (campi or []):
        v = out.get(k)
        if isinstance(v, str) and v.strip():
            out[k] = traduci(v, lang)
    return out


def traduci_molti(testi, lang="it", solo_cache=False):
    """Traduce molte stringhe IT in un colpo solo: UNA sola SELECT per leggere tutta la cache.
    Ritorna dict {testo_it: traduzione}. Se solo_cache=True NON chiama mai l'AI dal vivo: le
    stringhe non ancora in cache restano in italiano (fallback onesto, zero rischio di timeout).
    Pensato per liste grandi e statiche (es. l'intero catalogo strumenti) servite sulla hot path."""
    testi = [t for t in (testi or []) if isinstance(t, str) and t.strip()]
    out = {t: t for t in testi}  # default: italiano
    if lang == "it" or lang not in ("en", "es") or not testi or not DATABASE_URL:
        return out
    uniq = list(dict.fromkeys(testi))
    conn = None
    try:
        conn = _get_conn(); cur = conn.cursor()
        _ensure_cache(cur)
        chiavi = {_chiave(t, lang): t for t in uniq}
        cur.execute("SELECT chiave, traduzione FROM cache_traduzioni WHERE chiave = ANY(%s)",
                    (list(chiavi.keys()),))
        trovati = set()
        for k, trad in cur.fetchall():
            if k in chiavi:
                out[chiavi[k]] = trad
                trovati.add(chiavi[k])
        mancanti = [t for t in uniq if t not in trovati]
        if mancanti and not solo_cache:
            from ai_gateway import route_fast
            _lingua = "inglese" if lang == "en" else "spagnolo"
            for t in mancanti:
                prompt = (f"Traduci in {_lingua} questo testo tecnico di ristorazione, mantenendo numeri, "
                          f"unità di misura e termini tecnici. Rispondi SOLO con la traduzione, niente altro:\n\n{t}")
                try:
                    trad = (route_fast(prompt, max_tokens=300) or "").strip()
                except Exception:
                    trad = ""
                if trad:
                    out[t] = trad
                    cur.execute("INSERT INTO cache_traduzioni (chiave, testo_it, lang, traduzione) "
                                "VALUES (%s,%s,%s,%s) ON CONFLICT (chiave) DO NOTHING",
                                (_chiave(t, lang), t, lang, trad))
            conn.commit()
        cur.close(); _release_conn(conn)
        return out
    except Exception:
        try:
            if conn: _release_conn(conn)
        except Exception:
            pass
        return out


# ── Chiusura bypass AI (B4, B5): traduzioni dal vivo di testi con numeri dell'utente ──
# /calcola e /v1/quaderno/insight con lang=en/es traducono testi che contengono i numeri mandati
# dall'utente («Per 1234g di impasto…»): prima ogni numero nuovo era un testo nuovo, quindi una
# chiamata AI nuova e una riga nuova in cache_traduzioni. Ora:
#  1. i numeri si tolgono dal testo e si traduce il MODELLO di frase («Per {0}g di impasto…»):
#     stesso modello con numeri diversi = una sola traduzione, poi sempre dalla cache;
#  2. i modelli già in cache non costano niente e non consumano il limitatore;
#  3. ogni modello non in cache passa dal limitatore al minuto delle pagine pubbliche (budget
#     «traduzioni:»); oltre il limite il testo resta in italiano, senza errore (come quando l'AI
#     non risponde).
# Il testo del prompt di traduzione NON cambia: cambia solo il testo che gli si passa (numeri
# sostituiti da {0}, {1}…). Se la traduzione non contiene esattamente i segnaposto attesi, si
# risponde con il testo italiano originale.
import re as _re

_RE_NUMERO = _re.compile(r"(?<![\w{])\d+(?:[.,]\d+)*")   # non dentro parole (CO2, Q10)
_RE_SEGNAPOSTO = _re.compile(r"\{(\d+)\}")


def modello_senza_numeri(testo):
    """(modello, numeri): i numeri del testo diventano {0}, {1}… Un testo che contiene già
    parentesi graffe resta com'è (nessun segnaposto)."""
    if "{" in testo or "}" in testo:
        return testo, []
    numeri = []

    def _sost(m):
        numeri.append(m.group(0))
        return "{%d}" % (len(numeri) - 1)

    return _RE_NUMERO.sub(_sost, testo), numeri


def _rimetti_numeri(traduzione, numeri):
    """La traduzione del modello con i numeri al loro posto, oppure None se i segnaposto della
    traduzione non sono esattamente {0}…{n-1}, ognuno una volta sola."""
    trovati = sorted(int(x) for x in _RE_SEGNAPOSTO.findall(traduzione))
    if trovati != list(range(len(numeri))):
        return None
    return _RE_SEGNAPOSTO.sub(lambda m: numeri[int(m.group(1))], traduzione)


def traduci_testi_dal_vivo(testi, lang="it", prefisso_limite="traduzioni:"):
    """Traduce una lista di testi generati con i numeri dell'utente. Ritorna una lista della stessa
    lunghezza (testo italiano dove la traduzione non c'è). Da chiamare dentro una richiesta HTTP
    (usa il limitatore delle pagine pubbliche)."""
    testi = list(testi or [])
    if lang not in ("en", "es"):
        return testi
    pezzi = []
    for t in testi:
        if isinstance(t, str) and t.strip():
            pezzi.append(modello_senza_numeri(t))
        else:
            pezzi.append((None, []))
    modelli = list(dict.fromkeys(m for m, _ in pezzi if m))
    if not modelli:
        return testi
    tradotti = traduci_molti(modelli, lang, solo_cache=True)
    mancanti = [m for m in modelli if tradotti.get(m, m) == m]
    if mancanti:
        from utils import entro_limite_ai_pubblico
        for m in mancanti:
            if not entro_limite_ai_pubblico(prefisso_limite):
                break   # oltre il limite: il resto resta in italiano
            tradotti[m] = traduci(m, lang)
    out = []
    for t, (m, numeri) in zip(testi, pezzi):
        if not m:
            out.append(t)
            continue
        tr = tradotti.get(m, m)
        if tr == m:
            out.append(t)
        elif numeri:
            pieno = _rimetti_numeri(tr, numeri)
            out.append(pieno if pieno is not None else t)
        else:
            out.append(tr)
    return out


def traduci_dict_dal_vivo(d, lang="it", campi=None):
    """Come traduci_dict, ma con traduci_testi_dal_vivo (modello senza numeri + limitatore)."""
    if lang not in ("en", "es") or not isinstance(d, dict):
        return d
    out = dict(d)
    chiavi = [k for k in (campi or []) if isinstance(out.get(k), str) and out.get(k).strip()]
    for k, v in zip(chiavi, traduci_testi_dal_vivo([out[k] for k in chiavi], lang)):
        out[k] = v
    return out
