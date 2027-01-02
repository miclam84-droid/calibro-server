# ============================================================
# sicurezza_csp.py — Content-Security-Policy (PR sicurezza-admin, 02/01/2027, audit sicurezza §7).
#
# 1) CSP MINIMA, BLOCCANTE, su tutte le risposte. Non tocca script, stili, immagini, font né
#    connessioni: chiude solo quattro porte che Matter non usa, quindi non rompe nulla:
#       object-src 'none'       niente <object>/<embed> (plugin)
#       base-uri 'self'         un <base> iniettato non può dirottare i link relativi
#       form-action 'self'      un modulo iniettato non può spedire dati a un altro sito
#       frame-ancestors 'self'  come X-Frame-Options SAMEORIGIN (già attivo)
#    Se la rotta ha già messo una CSP (es. frame-ancestors 'none' sulle pagine HACCP e collegamento),
#    le sue direttive restano com'erano (più strette) e si aggiungono solo quelle mancanti.
#
# 2) CSP DI SOLA MISURA (Content-Security-Policy-Report-Only), solo sulle pagine HTML:
#       script-src 'self'; report-uri /csp-report
#    Non blocca niente: il browser segnala a /csp-report ogni script inline o esterno che una CSP
#    vera bloccherebbe. Serve a contare quanti inline restano prima di rendere bloccante script-src
#    (che è la parte che fermerebbe il furto del token in caso di XSS). Vedi routes/csp_report.py.
# ============================================================

CSP_MINIMA = (
    ("object-src", "'none'"),
    ("base-uri", "'self'"),
    ("form-action", "'self'"),
    ("frame-ancestors", "'self'"),
)
PERCORSO_REPORT = "/csp-report"
CSP_MISURA = f"script-src 'self'; report-uri {PERCORSO_REPORT}"


def unisci_csp(esistente):
    """CSP minima unita a quella già presente: le direttive già presenti non si toccano."""
    parti = [p.strip() for p in (esistente or "").split(";") if p.strip()]
    presenti = {p.split()[0].lower() for p in parti}
    for nome, valore in CSP_MINIMA:
        if nome not in presenti:
            parti.append(f"{nome} {valore}")
    return "; ".join(parti)


def applica(resp, percorso=""):
    """Mette le due intestazioni sulla risposta. Non fa mai fallire la risposta."""
    try:
        resp.headers["Content-Security-Policy"] = unisci_csp(resp.headers.get("Content-Security-Policy"))
        if (resp.mimetype == "text/html" and percorso != PERCORSO_REPORT
                and "Content-Security-Policy-Report-Only" not in resp.headers):
            resp.headers["Content-Security-Policy-Report-Only"] = CSP_MISURA
    except Exception:
        pass
    return resp
