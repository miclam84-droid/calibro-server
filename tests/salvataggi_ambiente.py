"""Ambiente comune ai test «salvataggi verificati da utente» (criterio di lancio C9, 23/12).

Un database NUOVO sul Postgres usa-e-getta della fixture `pg` (tests/test_cancella_account.py:
initdb in una cartella temporanea, spento alla fine). Nessun database del progetto, nessuna
DATABASE_URL vera: i moduli ricevono una connessione nuova per ogni richiesta (come dal pool).

Servizi esterni simulati:
- email (Resend): le email finiscono in una lista (`posta`), da cui il test prende il link di conferma;
- AI: nessuna chiave; dove una pagina chiama l'AI (/chiedi, /v1/diagnosi) la risposta è finta,
  data dal browser (vedi il test Playwright).
"""
import re

import flask

import auth
import db
import oss
import routes.auth_routes as ar
import routes.conversazioni as conversazioni
import routes.esperimenti as esperimenti
import routes.listino as listino
import routes.quaderno_unico as quaderno_unico
import routes.stato as stato
import utils

from js_funzioni import RADICE

# Tabelle che il codice NON crea da solo (le altre — quaderno_record, misure_banco,
# stato_fenomeni, conversazioni, verifica_email, esperimenti_completati — nascono al primo uso
# col loro schema vero). utenti.bloccato_il come dopo sql/B1_utenti_bloccato.sql.
SCHEMA = {
    "utenti": "id SERIAL PRIMARY KEY, ts TIMESTAMPTZ DEFAULT NOW(), email TEXT UNIQUE NOT NULL, "
              "password_h TEXT NOT NULL, piano TEXT DEFAULT 'free', attivo BOOLEAN DEFAULT TRUE, "
              "profilo_sensoriale JSONB, bloccato_il TIMESTAMPTZ, bloccato_motivo TEXT",
    "sessioni": "token TEXT PRIMARY KEY, user_id INTEGER REFERENCES utenti(id), ts TIMESTAMPTZ DEFAULT NOW(), "
                "scade TIMESTAMPTZ DEFAULT NOW() + INTERVAL '30 days'",
    "nodes": "id TEXT PRIMARY KEY, type TEXT NOT NULL, name TEXT NOT NULL, domain TEXT, data JSONB DEFAULT '{}'",
    "esperimenti_pratici": "id SERIAL PRIMARY KEY, fenomeno_id TEXT UNIQUE, disciplina TEXT, testo TEXT NOT NULL, "
                           "quantitativo BOOLEAN DEFAULT FALSE, creato_il TIMESTAMP DEFAULT NOW()",
}

MODULI_DB = (db, auth, ar, stato, quaderno_unico, conversazioni, esperimenti, oss)


def nuovo_db(pg):
    """Crea un database vuoto con SCHEMA; restituisce la funzione che apre una connessione."""
    psycopg2 = pg["psycopg2"]
    pg["n"] += 1
    nome = f"salvataggi{pg['n']}"
    base = {k: pg[k] for k in ("host", "port", "user")}
    adm = psycopg2.connect(dbname="postgres", **base)
    adm.autocommit = True
    adm.cursor().execute(f"CREATE DATABASE {nome} ENCODING 'UTF8' TEMPLATE template0")
    adm.close()

    def nuova():
        c = psycopg2.connect(dbname=nome, **base)
        c.set_client_encoding("UTF8")
        return c

    c = nuova()
    cur = c.cursor()
    for t, col in SCHEMA.items():
        cur.execute(f"CREATE TABLE {t} ({col})")
    # dato di PROVA (inventato, solo per percorrere «Provalo al banco»)
    cur.execute("INSERT INTO nodes (id, type, name, domain) VALUES ('fen-acidita', 'Fenomeno', 'Acidità', 'bar')")
    cur.execute("INSERT INTO esperimenti_pratici (fenomeno_id, disciplina, testo) VALUES "
                "('fen-acidita', 'bar', 'TESTO DI PROVA: assaggia un succo prima e dopo averlo diluito.')")
    c.commit()
    c.close()
    return nuova


def collega(mp, nuova, base_url):
    """Collega i moduli al database di prova (monkeypatch `mp`) e restituisce (app, posta)."""
    def chiudi(c):
        try:
            c.close()
        except Exception:
            pass
    for mod in MODULI_DB:
        if hasattr(mod, "_get_conn"):
            mp.setattr(mod, "_get_conn", nuova)
        if hasattr(mod, "_release_conn"):
            mp.setattr(mod, "_release_conn", chiudi)
        if hasattr(mod, "DATABASE_URL"):
            mp.setattr(mod, "DATABASE_URL", "postgres://test-locale")
    mp.setattr(oss, "_TABLE_PRONTA", False)
    # limitatori in memoria: azzerati (più iscrizioni e accessi dallo stesso 127.0.0.1)
    for nome in ("_rate_store", "_rate_store_login", "_rate_store_ai"):
        if hasattr(utils, nome):
            mp.setattr(utils, nome, {})
    mp.setenv("MATTER_BASE_URL", base_url)
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "MISTRAL_API_KEY", "RESEND_API_KEY"):
        mp.delenv(k, raising=False)

    posta = []

    def finta_email(to, subject, body_html, body_text=None):
        posta.append({"to": to, "subject": subject, "html": body_html})
        return True

    mp.setattr(ar, "_invia_email_resend", finta_email)
    mp.setattr(ar, "_invia_email_resend_esito",
               lambda *a, **k: (finta_email(*a, **k), {"provider": "resend", "esito": "inviata"})[1])

    from routes.account_nuovo import bp_account_nuovo
    from routes.causa_nuovo import bp_causa_nuovo
    from routes.chat_nuovo import bp_chat_nuovo
    from routes.pagina_quaderno import bp_pag_quaderno
    import routes.pwa as pwa

    app = flask.Flask("salvataggi_prova", root_path=RADICE, template_folder="templates", static_folder="static")
    for bp in (ar.bp, stato.bp, quaderno_unico.bp_quaderno2, listino.bp_listino, conversazioni.bp_conv,
               esperimenti.bp_exp, bp_account_nuovo, bp_causa_nuovo, bp_chat_nuovo, bp_pag_quaderno, pwa.bp):
        app.register_blueprint(bp)
    return app, posta


def link_conferma(posta, email, tipo="verifica"):
    """Il percorso /account?<tipo>=… (verifica o reset) dell'ultima email arrivata a `email`."""
    for m in reversed(posta):
        if m["to"] == email:
            trovato = re.search(r"(/account\?%s=[\w\-]+)" % tipo, m["html"])
            if trovato:
                return trovato.group(1)
    return None
