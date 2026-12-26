# ============================================================
# ponte_cifra.py — D0 M3: il PONTE della via vecchia di Cifra (D0 v2 §3, Q2 del revisore).
#
# Via vecchia = chiave di servizio (MATTER_SERVICE_KEY, o la precedente durante la rotazione)
# più, per le ricette, X-User-Email (già limitata dalla #850 alle email in
# MATTER_CIFRA_EMAIL_CONSENTITE, oggi vuota). Il decoratore unico richiede_collegamento
# (collegamento.py) la accetta SOLO mentre il ponte è aperto:
#   - la data di chiusura sta in MATTER_PONTE_CIFRA_FINO_AL (AAAA-MM-GG, ultimo giorno ammesso);
#   - non può superare PONTE_DATA_MASSIMA, scritta qui: un valore oltre viene ridotto a
#     PONTE_DATA_MASSIMA. Allungarla richiede una PR revisionata;
#   - variabile mancante o illeggibile = ponte CHIUSO (fail-closed);
#   - alla data Matter rifiuta da solo (401), senza deploy: il confronto è con l'orologio a ogni
#     richiesta, nessuna cache;
#   - sulle risposte via ponte: «Deprecation» (RFC 9745) e «Sunset» (RFC 8594).
# Il giorno finisce a mezzanotte UTC (01:00 in Italia d'inverno): nessuna dipendenza dai fusi.
# Chiusura anticipata dopo 7 giorni senza chiamate ponte (D0 v2 §3): NON automatica; si legge
# il conteggio giornaliero (conteggi_giornalieri) e si toglie la variabile a mano.
# Fine del ponte (M4): si toglie questo modulo con la via vecchia.
# ============================================================
import datetime
import os

# Massimo 30 giorni da oggi, 25/12/2026 (Q2): 25/12/2026 + 30 giorni = 24/01/2027.
PONTE_DATA_MASSIMA = datetime.date(2027, 1, 24)
# Da quando la via vecchia è dichiarata deprecata (intestazione Deprecation): la data di M3.
PONTE_DEPRECATO_DAL = datetime.date(2026, 12, 25)
VARIABILE = "MATTER_PONTE_CIFRA_FINO_AL"

_UTC = datetime.timezone.utc


def adesso():
    """Orologio del ponte (UTC). Un punto solo, così i test simulano la data."""
    return datetime.datetime.now(_UTC)


def fino_al():
    """Ultimo giorno ammesso (date) oppure None (variabile assente o illeggibile: ponte chiuso).
    Un valore oltre PONTE_DATA_MASSIMA vale PONTE_DATA_MASSIMA."""
    grezzo = (os.environ.get(VARIABILE) or "").strip()
    if not grezzo:
        return None
    try:
        d = datetime.date.fromisoformat(grezzo)
    except ValueError:
        return None
    if len(grezzo) != 10:                       # solo AAAA-MM-GG
        return None
    return min(d, PONTE_DATA_MASSIMA)


def _fine(giorno):
    """Primo istante NON più ammesso: la mezzanotte UTC dopo l'ultimo giorno."""
    return datetime.datetime.combine(giorno + datetime.timedelta(days=1), datetime.time(0), _UTC)


def aperto(istante=None):
    """True se la via vecchia è ammessa adesso (o all'istante dato)."""
    f = fino_al()
    if f is None:
        return False
    return (istante or adesso()) < _fine(f)


def intestazioni():
    """Deprecation (RFC 9745: data come «@secondi») e, se la data è nota, Sunset (RFC 8594:
    HTTP-date del primo istante non più ammesso)."""
    dep = datetime.datetime.combine(PONTE_DEPRECATO_DAL, datetime.time(0), _UTC)
    h = {"Deprecation": "@%d" % int(dep.timestamp())}
    f = fino_al()
    if f is not None:
        h["Sunset"] = _fine(f).strftime("%a, %d %b %Y %H:%M:%S GMT")
    return h


def stato():
    """Per l'admin: aperto, ultimo giorno, giorni rimasti (0 = oggi è l'ultimo), massimo."""
    f = fino_al()
    ora = adesso()
    return {"aperto": aperto(ora), "fino_al": f.isoformat() if f else None,
            "giorni_rimasti": max(-1, (f - ora.date()).days) if f else None,
            "data_massima": PONTE_DATA_MASSIMA.isoformat(), "variabile": VARIABILE}


def conteggi_giornalieri(cur, giorni=30):
    """Chiamate ponte per giorno (UTC) negli ultimi `giorni`, dal registro: [(giorno, ok, rifiutate)]."""
    cur.execute(
        "SELECT (ts AT TIME ZONE 'UTC')::date AS g, count(*) FILTER (WHERE esito = 'ok'), "
        "count(*) FILTER (WHERE esito <> 'ok') FROM collegamento_accessi "
        "WHERE meccanismo = 'ponte' AND ts >= now() - make_interval(days => %s) GROUP BY g ORDER BY g",
        (int(giorni),))
    return [(r[0].isoformat(), int(r[1]), int(r[2])) for r in cur.fetchall()]
