# ============================================================
# utils.py — piccoli helper trasversali: messaggi di errore localizzati,
# rate limiting per IP. Usati da auth-routes, lezione, chat.
# ============================================================
import re as _re
import time as _time


# ─── device_id: MAI il token di sessione (corsia veloce sicurezza, revisore 19/12) ───
# Il token di sessione è secrets.token_urlsafe(32) (auth._genera_token): 43 caratteri
# [A-Za-z0-9_-]. Alcune pagine lo usavano come device_id quando mancava matter_device_id,
# e il feed pubblico della community restituiva il device_id dell'autore: un token vivo
# poteva finire in pubblico. Ogni lettura di un device_id dalla richiesta (header
# X-Device-Id, corpo, query) passa da qui.
_RE_FORMATO_TOKEN_SESSIONE = _re.compile(r"[A-Za-z0-9_-]{43}")
_RE_UUID_36 = _re.compile(r"[0-9a-fA-F-]{36}")   # stessa regola di sempre di routes/stato.py


def device_id_valido(valore, uuid=False, max_len=None):
    """device_id ripulito dagli spazi, oppure "" = da trattare come ASSENTE.
    - "" se non è testo o se ha il formato di un token di sessione (mai un identificativo
      del dispositivo);
    - uuid=True: "" se non è un UUID da 36 caratteri (solo dove la rotta lo chiedeva già);
    - max_len: taglia alla lunghezza che la rotta usava già (es. 80)."""
    if not isinstance(valore, str):
        return ""
    v = valore.strip()
    if not v or _RE_FORMATO_TOKEN_SESSIONE.fullmatch(v):
        return ""
    if uuid and not _RE_UUID_36.fullmatch(v):
        return ""
    return v[:max_len] if max_len else v


def _err(codice, lang="it"):
    """Restituisce il messaggio di errore nella lingua richiesta."""
    MSGS = {
        "email_gia_registrata": {
            "it": "email già registrata",
            "en": "email already registered",
            "es": "email ya registrado"
        },
        "credenziali_non_valide": {
            "it": "credenziali non valide",
            "en": "invalid credentials",
            "es": "credenciales no válidas"
        },
        "email_password_obbligatorie": {
            "it": "email e password obbligatorie",
            "en": "email and password required",
            "es": "email y contraseña requeridos"
        },
        "account_non_attivo": {
            "it": "Account non ancora attivo. Controlla la tua email.",
            "en": "Account not yet active. Check your email.",
            "es": "Cuenta aún no activa. Revisa tu email."
        },
        "troppi_tentativi_accesso": {
            "it": "Troppi tentativi di accesso. Riprova tra qualche minuto.",
            "en": "Too many sign-in attempts. Try again in a few minutes.",
            "es": "Demasiados intentos de acceso. Inténtalo de nuevo en unos minutos."
        },
        "troppi_tentativi": {
            "it": "Troppi tentativi. Aspetta un minuto e riprova.",
            "en": "Too many attempts. Wait a minute and try again.",
            "es": "Demasiados intentos. Espera un minuto e inténtalo de nuevo."
        },
        "autenticazione_richiesta": {
            "it": "autenticazione richiesta",
            "en": "authentication required",
            "es": "autenticación requerida"
        },
        "pro_required": {
            "it": "Le lezioni dalla 2 in poi sono disponibili con Matter Lab Pro.",
            "en": "Lessons from step 2 onwards are available with Matter Lab Pro.",
            "es": "Las lecciones desde el paso 2 están disponibles con Matter Lab Pro."
        },
        "trial_esaurito": {
            "it": "Hai esaurito le 5 chat di prova.",
            "en": "You have used all 5 trial chats.",
            "es": "Has agotado las 5 conversaciones de prueba."
        },
    }
    msg = MSGS.get(codice, {})
    return msg.get(lang) or msg.get("it") or codice


import time as _time
import threading as _threading
# PR worker a thread (revisore 13/12): con più richieste nello stesso processo, il controllo
# "conta e poi aggiungi" dei limiti deve essere atomico, altrimenti due richieste partite insieme
# passano entrambe (una chiamata al modello in più). RLock: _check_rate_limit chiama quello del login.
_RATE_LOCK = _threading.RLock()
_rate_store = {}  # {ip: [timestamp, ...]}
_RATE_LIMIT = 120  # max 120 richieste (uso reale: un pro apre più schede di fila, un locale ha più device su stesso IP)
_RATE_WINDOW = 60  # per minuto

# ── Rate limit DEDICATO e più STRETTO per il LOGIN ──
# Il login è il bersaglio naturale del brute-force di credenziali: il limite generico
# (120/min, volutamente largo per chat/atlante dietro NAT) lascia troppo spazio a un
# attaccante che prova password. Gli diamo un budget separato e molto più stretto, per IP.
# Store separato: non intacca né è intaccato dagli altri endpoint.
_rate_store_login = {}    # {ip: [timestamp, ...]}
_RATE_LIMIT_LOGIN = 10    # max 10 tentativi di login
_RATE_WINDOW_LOGIN = 60   # al minuto, per IP

# endpoint/paths che devono passare dal limite login stretto (il login chiama _check_rate_limit)
_LOGIN_ENDPOINTS = ("auth_routes.login",)
_LOGIN_PATH_SUFFIXES = ("/auth/login",)

def _check_rate_limit_login(ip):
    """Rate limit stretto, dedicato al login (anti brute-force). True=consentito, False=superato."""
    with _RATE_LOCK:
        now = _time.time()
        if ip not in _rate_store_login:
            _rate_store_login[ip] = []
        _rate_store_login[ip] = [t for t in _rate_store_login[ip] if now - t < _RATE_WINDOW_LOGIN]
        if len(_rate_store_login[ip]) >= _RATE_LIMIT_LOGIN:
            return False
        _rate_store_login[ip].append(now)
        return True

# ── Limite dei login SBAGLIATI per EMAIL (PR sicurezza-admin, audit R9/§3) ──
# Il limite per IP non ferma chi prova password su UN account cambiando IP. Qui si contano i login
# falliti per email (anche per email che non esistono: così il rifiuto non dice se l'account c'è),
# al massimo 10 ogni 15 minuti; oltre, quell'email non può entrare finché i fallimenti più vecchi
# non escono dalla finestra, anche con la password giusta (il controllo viene PRIMA della password,
# altrimenti resterebbe un oracolo). Un login riuscito azzera il conto.
# Compromesso noto: chi conosce l'email di qualcuno può tenerlo fuori per 15 minuti alla volta
# sbagliando apposta (blocco per account). In memoria, per processo (2 processi gunicorn = fino a
# 20 fallimenti): da spostare in Postgres insieme agli altri limiti. La chiave è l'impronta SHA-256
# dell'email, non l'email.
_rate_store_login_email = {}      # {sha256(email): [istanti dei fallimenti]}
_LIMITE_LOGIN_EMAIL = 10
_FINESTRA_LOGIN_EMAIL = 15 * 60
_MAX_CHIAVI_LOGIN_EMAIL = 20000


def _chiave_email(email):
    import hashlib as _hl
    return _hl.sha256(("matter-login|" + (email or "").strip().lower()).encode("utf-8")).hexdigest()


def login_email_bloccata(email):
    """True se questa email ha già troppi login sbagliati nella finestra (non conta un tentativo)."""
    with _RATE_LOCK:
        now = _time.time()
        k = _chiave_email(email)
        t = [x for x in _rate_store_login_email.get(k, ()) if now - x < _FINESTRA_LOGIN_EMAIL]
        if t:
            _rate_store_login_email[k] = t
        else:
            _rate_store_login_email.pop(k, None)
        return len(t) >= _LIMITE_LOGIN_EMAIL


def login_email_fallito(email):
    with _RATE_LOCK:
        now = _time.time()
        if len(_rate_store_login_email) >= _MAX_CHIAVI_LOGIN_EMAIL:   # memoria con un tetto
            for kk in [kk for kk, v in _rate_store_login_email.items()
                       if not v or now - v[-1] >= _FINESTRA_LOGIN_EMAIL]:
                _rate_store_login_email.pop(kk, None)
            if len(_rate_store_login_email) >= _MAX_CHIAVI_LOGIN_EMAIL:
                _rate_store_login_email.pop(next(iter(_rate_store_login_email)))
        k = _chiave_email(email)
        t = [x for x in _rate_store_login_email.get(k, ()) if now - x < _FINESTRA_LOGIN_EMAIL]
        t.append(now)
        _rate_store_login_email[k] = t[-_LIMITE_LOGIN_EMAIL:]


def login_email_riuscito(email):
    with _RATE_LOCK:
        _rate_store_login_email.pop(_chiave_email(email), None)


def _e_richiesta_login():
    """True se la richiesta corrente è il login. Robusto fuori da un request context."""
    try:
        from flask import request as _rq
        ep = _rq.endpoint or ""
        path = _rq.path or ""
    except Exception:
        return False
    if ep in _LOGIN_ENDPOINTS:
        return True
    return any(path.endswith(sfx) for sfx in _LOGIN_PATH_SUFFIXES)

def _check_rate_limit(ip):
    """Rate limit per IP sugli endpoint che lo chiamano.
    Sul login applica un limite dedicato molto più stretto (anti brute-force di credenziali),
    senza toccare l'endpoint: il login passa già di qui."""
    # il login ha un budget separato e stretto
    if _e_richiesta_login():
        return _check_rate_limit_login(ip)
    with _RATE_LOCK:
        now = _time.time()
        if ip not in _rate_store:
            _rate_store[ip] = []
        # rimuovi richieste fuori dalla finestra
        _rate_store[ip] = [t for t in _rate_store[ip] if now - t < _RATE_WINDOW]
        if len(_rate_store[ip]) >= _RATE_LIMIT:
            return False
        _rate_store[ip].append(now)
        return True


def _profilo_default():
    """Profilo sensoriale neutro di partenza (tutti i pesi a 5)."""
    return {
        "acido": 5.0, "dolce": 5.0, "amaro": 5.0,
        "salato": 5.0, "umami": 5.0, "grasso": 5.0,
        "piccante": 5.0, "astringente": 5.0, "affumicato": 5.0,
        "_n": 0  # numero di interazioni
    }

def _aggiorna_profilo(profilo, ingrediente, abbinamento, voto, disciplina):
    """Aggiorna il profilo sensoriale dell'utente in base al feedback.
    Usa un learning rate decrescente: le prime interazioni pesano di più.
    """
    import psycopg2
    from config import DATABASE_URL
    from db import _get_conn, _release_conn
    # Cerca il profilo sensoriale dell'ingrediente abbinato nel DB
    if not DATABASE_URL:
        return profilo
    try:
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute("""
            SELECT data FROM nodes
            WHERE type='Ingrediente'
            AND (lower(name) LIKE lower(%s) OR lower(id) LIKE lower(%s))
            LIMIT 1
        """, (f"%{abbinamento}%", f"%ing-{abbinamento.lower().replace(' ','-')}%"))
        row = cur.fetchone()
        cur.close(); _release_conn(conn)
        if not row:
            return profilo
        d = row[0] if isinstance(row[0], dict) else {}
        ps = d.get("profilo_sensoriale", {})
    except Exception:
        return profilo

    # Learning rate decrescente: lr = 0.3 / (1 + n/10)
    n = profilo.get("_n", 0)
    lr = 0.3 / (1 + n / 10)

    dim_map = {
        "acido": "acido", "dolce": "dolce", "amaro": "amaro",
        "salato": "salato", "umami": "umami", "grasso": "grasso",
        "piccante": "piccante", "astringente": "astringente", "affumicato": "affumicato"
    }
    for dim in dim_map:
        ing_val = ps.get(dim, {})
        ing_score = ing_val.get("valore", 5) if isinstance(ing_val, dict) else float(ing_val or 5)
        delta = lr * voto * (ing_score - 5)  # sposta verso il profilo dell'ingrediente se like, via se dislike
        profilo[dim] = max(0.0, min(10.0, profilo.get(dim, 5.0) + delta))

    profilo["_n"] = n + 1
    return profilo

def _trial_consentito(user_id, ip, tipo="varie", limite=5):
    """Gate a PUNTI (struttura OpenAI).
    FREE: 5 assaggi chat TOTALI (non a tempo). Foto/voce mai (sono solo-Pro via _e_pro).
    PRO: fair use interno a punti (~budget €5/mese di costo AI), invisibile all'utente.
    Ritorna (consentito: bool, info: dict). Le funzioni gratis (atlante/mirino/calcolatori) non passano di qui.
    """
    from db import _get_conn, _release_conn
    # punti per tipo di chiamata (riflettono il costo relativo)
    PUNTI = {"chat": 1, "chat_operativa": 3, "foto": 5, "voce": 3, "diag": 1, "varie": 1}
    punti_uso = PUNTI.get(tipo, 1)
    FREE_ASSAGGI = 5        # assaggi chat totali per il free
    PRO_PUNTI_MESE = 300   # fair use Pro: ~budget interno mensile
    try:
        conn = _get_conn(); cur = conn.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS trial_uso (
            id SERIAL PRIMARY KEY, user_id TEXT, ip TEXT, tipo TEXT,
            costo_cent REAL DEFAULT 1.0, punti INTEGER DEFAULT 1, ts TIMESTAMPTZ DEFAULT NOW())""")
        cur.execute("ALTER TABLE trial_uso ADD COLUMN IF NOT EXISTS punti INTEGER DEFAULT 1")
        conn.commit()
        piano = "free"
        if user_id:
            cur.execute("SELECT piano FROM utenti WHERE id=%s", (user_id,))
            r = cur.fetchone()
            piano = (r[0] if r else "free") or "free"

        if piano == "pro":
            # PRO: fair use a punti sugli ultimi 30 giorni
            if user_id:
                cur.execute("SELECT COALESCE(SUM(punti),0) FROM trial_uso WHERE user_id=%s AND ts > NOW() - INTERVAL '30 days'", (user_id,))
                usati = int(cur.fetchone()[0] or 0)
                if usati + punti_uso > PRO_PUNTI_MESE:
                    cur.close(); _release_conn(conn)
                    return False, {"pro": True, "fair_use": True, "punti_usati": usati}
                cur.execute("INSERT INTO trial_uso (user_id, ip, tipo, punti) VALUES (%s,%s,%s,%s)", (user_id, ip, tipo, punti_uso))
                conn.commit()
            cur.close(); _release_conn(conn)
            return True, {"pro": True}

        # FREE: solo la chat ha assaggi; foto/voce sono bloccate altrove (_e_pro)
        # conto gli assaggi chat totali (senza finestra temporale: 5 e basta)
        if user_id:
            cur.execute("SELECT COUNT(*) FROM trial_uso WHERE user_id=%s AND tipo IN ('chat','chat_operativa','varie')", (user_id,))
        else:
            cur.execute("SELECT COUNT(*) FROM trial_uso WHERE ip=%s AND tipo IN ('chat','chat_operativa','varie')", (ip,))
        n = int(cur.fetchone()[0] or 0)
        if n >= FREE_ASSAGGI:
            cur.close(); _release_conn(conn)
            return False, {"assaggi_finiti": True, "usati": n, "totali": FREE_ASSAGGI}
        cur.execute("INSERT INTO trial_uso (user_id, ip, tipo, punti) VALUES (%s,%s,%s,%s)", (user_id, ip, tipo, punti_uso))
        conn.commit(); cur.close(); _release_conn(conn)
        return True, {"assaggio": True, "usati": n + 1, "rimasti": max(0, FREE_ASSAGGI - n - 1)}
    except Exception as e:
        print(f"[GATE] errore: {e}", flush=True)
        try:
            conn.rollback(); _release_conn(conn)
        except Exception:
            pass
        # fail-CLOSED: se non possiamo verificare il gate, NON concediamo.
        # (prima restituiva True → DB giù = feature a pagamento gratis.)
        return False, {"errore_check": True}


def _e_pro(user_id):
    """True solo se l'utente è Pro. Per feature riservate agli abbonati (foto, voce)."""
    if not user_id:
        return False
    from db import _get_conn, _release_conn
    try:
        conn = _get_conn(); cur = conn.cursor()
        cur.execute("SELECT piano FROM utenti WHERE id=%s", (user_id,))
        r = cur.fetchone()
        cur.close(); _release_conn(conn)
        return bool(r and r[0] == "pro")
    except Exception as e:
        print(f"[E_PRO] errore: {e}", flush=True)
        try:
            _release_conn(conn)
        except Exception:
            pass
        return False  # in dubbio, NON dà accesso (fail-closed: protegge i costi)


# ── Rate limit SEVERO per endpoint AI costosi (genera-ricetta, chat, nodo, abbina) ──
# Protegge il credito Claude: un endpoint AI pubblico senza freno = credito bruciabile in loop.
_rate_store_ai = {}      # {chiave: [timestamp, ...]}
_RATE_LIMIT_AI = 10      # max 10 chiamate AI
_RATE_WINDOW_AI = 60     # per minuto, per chiave (IP o device)

def _check_rate_limit_ai(chiave, limite=None):
    """Rate limit stretto per endpoint che chiamano l'AI. chiave = IP o device_id.
    limite: None = _RATE_LIMIT_AI (comportamento storico di /chiedi e simili).
    True se la richiesta è consentita, False se ha superato il limite."""
    import time as _t
    lim = _RATE_LIMIT_AI if limite is None else limite
    with _RATE_LOCK:
        now = _t.time()
        if chiave not in _rate_store_ai:
            _rate_store_ai[chiave] = []
        _rate_store_ai[chiave] = [t for t in _rate_store_ai[chiave] if now - t < _RATE_WINDOW_AI]
        if len(_rate_store_ai[chiave]) >= lim:
            return False
        _rate_store_ai[chiave].append(now)
        return True


# ── IP del client e limite AI delle pagine pubbliche (rilievi del revisore 17/12) ──
# Codice IDENTICO nelle PR #778, #779, #782: si uniscono in qualunque ordine senza conflitti.
#
# IP del client. In produzione l'app sta dietro UN proxy: l'edge HTTP di Railway.
# - La documentazione ufficiale di Railway dice che l'edge mette X-Real-IP con l'IP del client
#   (docs.railway.com/networking/public-networking/specs-and-limits).
# - Secondo le risposte di Railway sul suo forum, l'edge SOVRASCRIVE X-Real-IP e X-Forwarded-For
#   in arrivo: quello che manda il client viene sostituito, non tenuto.
# - X-Forwarded-For non è nella documentazione ufficiale e ci sono segnalazioni contrastanti
#   (aggiunto in coda o sostituito, un passaggio interno in più): lo usiamo solo come riserva,
#   e solo l'elemento aggiunto dal proxy fidato più esterno, contando da DESTRA. Il primo
#   elemento a sinistra è quello che un client può scrivere a mano: mai usato.
# IP_PROXY_FIDATI (variabile d'ambiente) = quanti proxy fidati stanno davanti all'app.
#   Default 1 (Railway). 0 = nessun proxy (sviluppo locale): conta solo la connessione.
#   Valore non valido = default 1.
# IP_FONTE (variabile d'ambiente) = 'x-real-ip' (default) oppure 'x-forwarded-for' (ignora
#   X-Real-IP: solo se la verifica in produzione mostrasse che X-Real-IP è falsificabile).
# Il comportamento reale dietro l'edge va verificato in produzione con /admin/ip-client
# (metodo in docs/sprint2/VERIFICA-PROXY-PRODUZIONE.md).

def _proxy_fidati():
    import os as _os
    try:
        n = int((_os.environ.get("IP_PROXY_FIDATI") or "1").strip())
    except ValueError:
        return 1
    return n if 0 <= n <= 10 else 1


def _ip_valido(testo):
    import ipaddress as _ipa
    try:
        return str(_ipa.ip_address((testo or "").strip()))
    except ValueError:
        return None


def ip_client_dettaglio():
    """IP del client e da dove viene. Non scrive né registra nulla.
    fonte: 'x-real-ip' (messo dall'edge), 'x-forwarded-for' (riserva, elemento del proxy
    fidato contando da destra) o 'connessione' (nessun header utilizzabile)."""
    import os as _os
    from flask import request as _rq
    n = _proxy_fidati()
    xff = [p.strip() for p in (_rq.headers.get("X-Forwarded-For") or "").split(",") if p.strip()]
    xri = (_rq.headers.get("X-Real-IP") or "").strip()
    out = {"ip": _rq.remote_addr or "?", "fonte": "connessione",
           "elementi_x_forwarded_for": len(xff), "x_real_ip_presente": bool(xri),
           "proxy_fidati": n}
    if n == 0:
        return out
    fonte = (_os.environ.get("IP_FONTE") or "x-real-ip").strip().lower()
    ip = _ip_valido(xri) if fonte != "x-forwarded-for" else None
    if ip:
        out.update(ip=ip, fonte="x-real-ip")
        return out
    ip = _ip_valido(xff[-n]) if len(xff) >= n else None
    if ip:
        out.update(ip=ip, fonte="x-forwarded-for")
    return out


def ip_client():
    """IP del client da usare per i limiti: solo il valore messo dal proxy fidato."""
    return ip_client_dettaglio()["ip"]


# Limite AI per processo. Il contatore _rate_store_ai vive nella memoria di UN processo:
# con N processi gunicorn ogni processo conta per conto suo e il limite effettivo diventa
# N volte tanto. Misura TEMPORANEA (non una garanzia anti-abuso): ogni processo concede
# _RATE_LIMIT_AI // N (minimo 1), così la somma su tutti i processi resta entro
# _RATE_LIMIT_AI al minuto. Con 2 processi: 5 per processo, al massimo 10 in tutto.
# Alternativa robusta (contatore condiviso): docs/sprint2/PROPOSTA-LIMITE-CONDIVISO.md.

def _worker_da_config(testo_conf, env):
    """Processi gunicorn come li sceglie gunicorn: 'workers' scritto in gunicorn.conf.py
    prevale; se il file non lo fissa con un numero, WEB_CONCURRENCY; altrimenti 1."""
    import ast as _ast
    trovato = None
    try:
        for nodo in _ast.parse(testo_conf or "").body:
            if (isinstance(nodo, _ast.Assign)
                    and any(isinstance(t, _ast.Name) and t.id == "workers" for t in nodo.targets)):
                v = nodo.value
                trovato = v.value if isinstance(v, _ast.Constant) and type(v.value) is int else None
    except SyntaxError:
        trovato = None
    if trovato is not None and trovato >= 1:
        return trovato
    try:
        return max(1, int(env.get("WEB_CONCURRENCY") or 1))
    except ValueError:
        return 1


_WORKER_CACHE = []


def _worker_gunicorn():
    """Processi gunicorn di questo servizio, letti UNA volta da gunicorn.conf.py del repo."""
    if not _WORKER_CACHE:
        import os as _os
        percorso = _os.path.join(_os.path.dirname(_os.path.abspath(__file__)), "gunicorn.conf.py")
        try:
            with open(percorso, encoding="utf-8") as f:
                testo = f.read()
        except OSError:
            testo = None
        _WORKER_CACHE.append(_worker_da_config(testo, _os.environ))
    return _WORKER_CACHE[0]


def limite_ai_per_processo():
    return max(1, _RATE_LIMIT_AI // _worker_gunicorn())


def _chiave_ip(ip):
    """Chiave di conto per un IP: IPv4 intero; IPv6 la rete /64 (chi ha una /64 dispone di
    miliardi di indirizzi e cambiarli a ogni richiesta non deve aggirare il limite)."""
    import ipaddress as _ipa
    try:
        a = _ipa.ip_address(ip)
    except ValueError:
        return ip
    if a.version == 6:
        if a.ipv4_mapped:
            return str(a.ipv4_mapped)
        return str(_ipa.ip_network(f"{a}/64", strict=False))
    return str(a)


def entro_limite_ai_pubblico(prefisso=""):
    """True se la richiesta è entro il limite AI delle pagine pubbliche (per processo).
    Conta per IP del client (ip_client; IPv6 per rete /64): è il controllo che vale.
    Se c'è, conta ANCHE per X-Device-Id: lo sceglie il client, quindi non è una garanzia,
    solo una restrizione in più (un device che cambia rete resta contato); cambiarlo a ogni
    richiesta non aggira il conto per IP.
    prefisso: '' = stesso budget di /chiedi (chiavi 'ip:'/'dev:'); 'supporto:' = budget a parte."""
    from flask import request as _rq
    lim = limite_ai_per_processo()
    if not _check_rate_limit_ai(f"{prefisso}ip:{_chiave_ip(ip_client())}", lim):
        return False
    dev = device_id_valido(_rq.headers.get("X-Device-Id"), max_len=80)
    if dev and not _check_rate_limit_ai(f"{prefisso}dev:{dev}", lim):
        return False
    return True


MSG_TROPPE_RICHIESTE_AI = "Troppe richieste in poco tempo. Aspetta un minuto e riprova."


def limite_ai_rotta(rotta, **extra):
    """Limitatore AI delle pagine pubbliche (lo stesso di abbina/quiz/supporto) con budget
    SEPARATO per rotta (prefisso '<rotta>:'). None = entro il limite; altrimenti la risposta
    429 pronta da restituire, PRIMA di qualunque chiamata AI. extra = campi in più nel corpo."""
    if entro_limite_ai_pubblico(f"{rotta}:"):
        return None
    from flask import jsonify as _js
    corpo = {"errore": "troppe_richieste", "messaggio": MSG_TROPPE_RICHIESTE_AI}
    corpo.update(extra)
    return _js(corpo), 429

def _chiave_rate():
    """Chiave per il rate limit: device_id se presente, altrimenti IP. Più equo dell'IP puro
    (dietro NAT più utenti condividono l'IP; il device_id li distingue)."""
    from flask import request as _rq
    dev = device_id_valido(_rq.headers.get("X-Device-Id"))
    if dev:
        return f"dev:{dev}"
    # IP solo dal proxy fidato (ip_client), mai il primo elemento di X-Forwarded-For (revisore 19/12)
    return "ip:" + ip_client()

def _ai_giu_response():
    """Risposta pulita quando l'AI non è disponibile (credito finito / provider giù).
    Meglio un 503 JSON leggibile che un 500 HTML brutto. Da usare nel except degli endpoint AI."""
    from flask import jsonify as _js
    return _js({"errore": "servizio_ai_non_disponibile",
                "messaggio": "Il servizio è momentaneamente non disponibile. Riprova tra poco."}), 503

