"""Aiuto per i test del CORPO delle rotte del perimetro Cifra (contratto v0, contenimento,
shelf life), che girano senza database dal 19/12 e prima di M3 entravano con la sola chiave di
servizio. Da D0 M3 le rotte stanno dietro il decoratore unico richiede_collegamento, che vuole
il database (registro, limiti): questi test NON provano l'autorizzazione (la provano, sul
database vero, tests/test_d0_m3_ponte_rotte.py e i test di M1/M2), quindi sostituiscono solo
collegamento._autorizza con una versione senza database:
  - chiave di servizio giusta (il controllo vero, a tempo costante, fatto dal decoratore) →
    autorizzata come via ponte, account `user_id`;
  - `sempre=True` → autorizzata anche senza intestazioni (i test che prima finivano _auth_cifra);
  - altrimenti → il rifiuto 401 VERO del decoratore (stessa forma: codice, contratto, azione).
Il peso del batch (400 oltre 200 articoli) resta quello vero."""
import collegamento as C


def ponte_finto(monkeypatch, user_id="u-test", sempre=False):
    from flask import request

    def autorizza(ambito, articoli, token, ponte, t0):
        if not (ponte or sempre) or (ambito == "ricette:leggi" and user_id is None):
            return C._rifiuto("autenticazione_richiesta")
        n = 1 if articoli is None else articoli(request)
        if type(n) is not int or n < 1:
            return C._rifiuto("articoli_non_validi")
        if n > C.MAX_ARTICOLI_BATCH:
            return C._rifiuto("troppi_articoli")
        return {"id_riga": None, "contesto": {
            "id": None, "user_id": user_id, "ambito": ambito, "versione_ambiti": None,
            "token_id": None, "impronta": None, "articoli": n, "meccanismo": "ponte"}}
    monkeypatch.setattr(C, "_autorizza", autorizza)
    monkeypatch.setattr(C, "_chiudi_riga", lambda *a, **k: None)
