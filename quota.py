# ============================================================
# quota.py — quota UNIFICATA per account (step 2, unificazione chat).
#
# ISOLATO: questo modulo NON e' ancora cablato nei gestori della chat. E' il
# pezzo che il revisore ha chiesto di implementare per primo, in isolamento, e
# da collaudare prima di ogni cablaggio.
#
# Principi (dal contratto + addendum concordati col revisore):
#  - UN turno utente = UN messaggio, qualunque sia il numero di motori attraversati.
#    messaggi = DIRITTI D'USO del piano; token = COSTI (vivono in ai_usage_log, non qui).
#  - Prenotazione ATOMICA: verifica+prenotazione in un unico UPDATE guardato, cosi'
#    due richieste simultanee non possono superare il limite (lock di riga Postgres).
#  - Quota per ACCOUNT, non per porta: non aggirabile passando dal FAB alla pagina.
#  - Rimborso IDEMPOTENTE: un messaggio che fallisce per causa NOSTRA viene rimborsato
#    una sola volta; un doppio rimborso non restituisce due slot.
#  - Idempotenza sui retry: lo stesso turn_id non riprenota.
#  - FAIL-OPEN: un errore della quota non deve mai rompere la chat.
# ============================================================
import os

from db import _get_conn, _release_conn


def _limite_messaggi(piano):
    """Messaggi/giorno per piano. Da env (aggiornabile senza deploy), default prudenti."""
    piano = (piano or "free").lower()
    if piano == "pro":
        try:
            return int(os.environ.get("QUOTA_MSG_PRO", "500"))
        except Exception:
            return 500
    try:
        return int(os.environ.get("QUOTA_MSG_FREE", "30"))
    except Exception:
        return 30


def _assicura(cur):
    cur.execute("""CREATE TABLE IF NOT EXISTS quota_account(
        account TEXT, giorno DATE,
        messaggi_usati INT DEFAULT 0, token_usati BIGINT DEFAULT 0,
        PRIMARY KEY(account, giorno))""")
    cur.execute("""CREATE TABLE IF NOT EXISTS quota_turni(
        turn_id TEXT PRIMARY KEY, account TEXT, giorno DATE,
        stato TEXT DEFAULT 'prenotato', creato TIMESTAMPTZ DEFAULT now())""")


def verifica_prenota(account, piano="free", turn_id=None):
    """Chiamata PRIMA di rispondere, da QUALSIASI porta. Ritorna (ok: bool, motivo: str).
    Atomica: la verifica del limite e la prenotazione sono un unico UPDATE guardato.
    Idempotente: se turn_id e' gia' registrato, non riprenota."""
    account = (account or "anon")[:120]
    limite = _limite_messaggi(piano)
    conn = None
    cur = None
    try:
        conn = _get_conn()
        cur = conn.cursor()
        _assicura(cur)
        # Idempotenza: un retry dello stesso turno non consuma un secondo messaggio.
        if turn_id:
            cur.execute("SELECT stato FROM quota_turni WHERE turn_id=%s", (turn_id,))
            r = cur.fetchone()
            if r:
                conn.commit()
                return (r[0] != "rifiutato", "gia_registrato")
        # Assicuro la riga del giorno (non distruttiva).
        cur.execute("INSERT INTO quota_account(account, giorno) VALUES(%s, CURRENT_DATE) "
                    "ON CONFLICT DO NOTHING", (account,))
        # PRENOTAZIONE ATOMICA: +1 solo se sotto il limite. Il lock di riga serializza
        # le richieste simultanee -> nessun overshoot.
        cur.execute("""UPDATE quota_account SET messaggi_usati = messaggi_usati + 1
            WHERE account=%s AND giorno=CURRENT_DATE AND messaggi_usati < %s
            RETURNING messaggi_usati""", (account, limite))
        ok = cur.fetchone() is not None
        if turn_id:
            cur.execute("""INSERT INTO quota_turni(turn_id, account, giorno, stato)
                VALUES(%s, %s, CURRENT_DATE, %s) ON CONFLICT (turn_id) DO NOTHING""",
                        (turn_id, account, "prenotato" if ok else "rifiutato"))
        conn.commit()
        return (ok, "ok" if ok else "limite_raggiunto")
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        # FAIL-OPEN: la quota non deve mai rompere la chat (anche se manca la connessione).
        return (True, "errore_quota_failopen")
    finally:
        if cur is not None:
            cur.close()
        if conn is not None:
            _release_conn(conn)


def registra_token(account, token):
    """Chiamata DOPO la risposta: somma i token realmente usati (anche sommando i passi
    di una richiesta mista). I token sono i COSTI; i diritti d'uso sono i messaggi."""
    account = (account or "anon")[:120]
    try:
        token = int(token or 0)
    except Exception:
        token = 0
    conn = None
    cur = None
    try:
        conn = _get_conn()
        cur = conn.cursor()
        _assicura(cur)
        cur.execute("""INSERT INTO quota_account(account, giorno, token_usati)
            VALUES(%s, CURRENT_DATE, %s)
            ON CONFLICT (account, giorno) DO UPDATE
            SET token_usati = quota_account.token_usati + %s""", (account, token, token))
        conn.commit()
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
    finally:
        if cur is not None:
            cur.close()
        if conn is not None:
            _release_conn(conn)


def rimborsa(account, turn_id):
    """Rimborso IDEMPOTENTE di un messaggio fallito per causa NOSTRA (timeout, 5xx).
    Porta il turno 'prenotato' -> 'rimborsato' in un atomo e decrementa il contatore
    solo se c'era davvero da rimborsare. Un doppio rimborso non restituisce due slot.
    NON tocca i costi (ai_usage_log): i token gia' spesi dal provider restano."""
    if not turn_id:
        return False
    conn = None
    cur = None
    try:
        conn = _get_conn()
        cur = conn.cursor()
        _assicura(cur)
        cur.execute("UPDATE quota_turni SET stato='rimborsato' "
                    "WHERE turn_id=%s AND stato='prenotato' RETURNING account", (turn_id,))
        r = cur.fetchone()
        if r:
            cur.execute("UPDATE quota_account SET messaggi_usati = GREATEST(messaggi_usati - 1, 0) "
                        "WHERE account=%s AND giorno=CURRENT_DATE", (r[0],))
        conn.commit()
        return bool(r)
    except Exception:
        try:
            conn.rollback()
        except Exception:
            pass
        return False
    finally:
        if cur is not None:
            cur.close()
        if conn is not None:
            _release_conn(conn)


def stato(account):
    """Lettura dello stato quota di oggi per un account (per il pannello/diagnostica)."""
    account = (account or "anon")[:120]
    conn = None
    cur = None
    try:
        conn = _get_conn()
        cur = conn.cursor()
        _assicura(cur)
        cur.execute("SELECT messaggi_usati, token_usati FROM quota_account "
                    "WHERE account=%s AND giorno=CURRENT_DATE", (account,))
        r = cur.fetchone()
        return {"account": account,
                "messaggi_usati": int(r[0]) if r else 0,
                "token_usati": int(r[1]) if r else 0}
    except Exception:
        return {"account": account, "messaggi_usati": 0, "token_usati": 0}
    finally:
        if cur is not None:
            cur.close()
        if conn is not None:
            _release_conn(conn)
