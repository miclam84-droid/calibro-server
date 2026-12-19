# ============================================================
# auth.py — account: tabelle utenti/sessioni, hashing e verifica password,
# token di sessione. Estratto da app.py senza modifiche di comportamento.
# ============================================================
import os
from flask import request

from config import DATABASE_URL
from db import _get_conn, _release_conn


def _admin_autenticato():
    """True se la request porta un ADMIN_SECRET valido (header o query param ?s=).
    Confronto timing-safe (hmac.compare_digest) per non esporre il segreto via timing."""
    import hmac
    atteso = os.environ.get("ADMIN_SECRET") or ""
    secret = request.headers.get("X-Admin-Secret", "") or request.args.get("s", "")
    return bool(atteso) and hmac.compare_digest(str(secret), str(atteso))


def _init_account_tables():
    """Crea le tabelle account se non esistono. Chiamata al primo avvio."""
    if not DATABASE_URL:
        return
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS utenti (
                id          SERIAL PRIMARY KEY,
                ts          TIMESTAMPTZ DEFAULT NOW(),
                email       TEXT UNIQUE NOT NULL,
                password_h  TEXT NOT NULL,
                piano       TEXT DEFAULT 'free',
                attivo      BOOLEAN DEFAULT TRUE
            )
        """)
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sessioni (
                token       TEXT PRIMARY KEY,
                user_id     INTEGER REFERENCES utenti(id),
                ts          TIMESTAMPTZ DEFAULT NOW(),
                scade       TIMESTAMPTZ DEFAULT NOW() + INTERVAL '30 days'
            )
        """)
        conn.commit(); cur.close(); _release_conn(conn)
    except Exception as e:
        print(f"[account tables] {e}")

def _hash_pw(password):
    """KDF forte (pbkdf2/scrypt via werkzeug). Sostituisce lo SHA-256 veloce,
    che era forzabile in caso di fuga del DB."""
    from werkzeug.security import generate_password_hash
    return generate_password_hash(password)

def _e_hash_legacy(stored):
    """True se lo hash è nel vecchio formato debole 'salt:hash' (SHA-256),
    da rigenerare col KDF forte al primo login."""
    return bool(stored) and not str(stored).startswith(("pbkdf2:", "scrypt:", "argon2:"))

def _verifica_pw(password, stored):
    """True se la password combacia. Gestisce sia i nuovi hash werkzeug sia
    i vecchi 'salt:hash' SHA-256 (che vanno migrati al primo login)."""
    if not stored:
        return False
    if _e_hash_legacy(stored):
        import hashlib
        try:
            salt, h = str(stored).split(":")
            return hashlib.sha256((salt + password).encode()).hexdigest() == h
        except Exception:
            return False
    from werkzeug.security import check_password_hash
    try:
        return check_password_hash(stored, password)
    except Exception:
        return False

def _genera_token():
    import secrets
    return secrets.token_urlsafe(32)

def _utente_da_token(token):
    """Restituisce user_id se il token è valido, non scaduto e l'account esiste ed è attivo.
    Account disattivato (attivo FALSE o NULL) o cancellato → None, come un token non valido."""
    if not DATABASE_URL or not token:
        return None
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute(
            "SELECT s.user_id FROM sessioni s JOIN utenti u ON u.id = s.user_id "
            "WHERE s.token=%s AND s.scade > NOW() AND u.attivo = TRUE",
            (token,))
        row = cur.fetchone()
        cur.close(); _release_conn(conn)
        return row[0] if row else None
    except Exception:
        return None


def blocca_account(cur, user_id):
    """True se l'account `user_id` esiste ed è attivo ADESSO, dentro la transazione di `cur`.

    Corsa con la cancellazione dell'account (revisore 19/12 sera): una richiesta valida il
    token, poi scrive in un'altra transazione; se nel frattempo la cancellazione ha fatto
    commit, la riga scritta resterebbe con l'id di un account che non esiste più.
    Rimedio: chi scrive chiama questa funzione come PRIMA istruzione della transazione della
    scrittura (prima anche di CREATE ... IF NOT EXISTS) e scrive solo se restituisce True.
    Prende un lucchetto condiviso (FOR KEY SHARE) sulla riga utenti, tenuto fino al commit:
     - cancellazione già in corso (cancellazione_account prende la riga FOR UPDATE): si aspetta
       il suo commit, poi la riga non c'è più → False → nessuna scrittura;
     - scrittura arrivata prima: la cancellazione aspetta il commit della scrittura e poi
       cancella anche la riga appena scritta.
    FOR KEY SHARE non blocca le altre scritture sulla riga utenti (piano, profilo, …): blocca
    solo la cancellazione. Un id non numerico conta come inesistente."""
    try:
        uid = int(str(user_id).strip())
    except (TypeError, ValueError):
        return False
    cur.execute("SELECT 1 FROM utenti WHERE id = %s AND attivo = TRUE FOR KEY SHARE", (uid,))
    return cur.fetchone() is not None


def id_per_registro(cur, user_id):
    """Per i registri (app_logs, funnel, contatori di prova): l'id utente da scrivere, oppure
    None se l'account non esiste più. Come blocca_account va chiamata come PRIMA istruzione
    della transazione della scrittura: la riga si scrive lo stesso, ma senza l'id di un
    account cancellato (stessa regola della cancellazione: si tengono i numeri, non chi)."""
    if user_id is None or str(user_id).strip() == "":
        return None
    return user_id if blocca_account(cur, user_id) else None
