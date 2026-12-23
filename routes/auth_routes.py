# ============================================================
# routes/auth_routes.py — endpoint autenticazione utenti.
# Dipende da: db, auth, notifiche, utils.
# ============================================================
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import os, json, secrets, logging
from flask import Blueprint, request, jsonify

from db import _get_conn, _release_conn
from routes.stato import merge_device_su_utente
from auth import (_hash_pw, _verifica_pw, _genera_token, _utente_da_token,
                  _init_account_tables, _e_hash_legacy)
from notifiche import _invia_email_resend, _invia_email_resend_esito, _solo_sigla
from utils import _err, _check_rate_limit, ip_client
from config import DATABASE_URL

bp = Blueprint("auth_routes", __name__)
_log = logging.getLogger(__name__)


def _matter_base_url():
    """Base URL pubblica (MATTER_BASE_URL) per i link di verifica/reset nelle email.

    Fail-loud: se la variabile d'ambiente manca NON si ricade in silenzio su un host
    fisso (genererebbe link verso il posto sbagliato, bug invisibile). Si logga un
    errore chiaro e si restituisce None; il chiamante decide se fallire esplicitamente
    (link essenziale) o saltare l'invio (email accessoria)."""
    base = (os.environ.get("MATTER_BASE_URL") or "").strip()
    if not base:
        _log.error("MATTER_BASE_URL non configurata: impossibile generare link corretti "
                   "(verifica email / reset password). Configurare la variabile d'ambiente.")
        return None
    return base.rstrip("/")


def _unisci_dispositivo_dopo_commit(dev, user_id, dove):
    """Unione dei dati del device anonimo con l'account (merge_device_su_utente), da chiamare
    SOLO dopo conn.commit() della verifica email o del login, con la connessione già restituita.

    Perché dopo (revisore 19/12 notte): l'unione usa una connessione sua e come prima istruzione
    controlla che l'account sia attivo leggendo i dati COMMITTATI (auth.blocca_account). Prima
    del commit della verifica l'account risulta ancora attivo=FALSE e l'unione non faceva niente.
    Ora quel controllo è anche la verifica che l'attivazione sia davvero committata: se non lo
    vede, l'esito è "account_non_attivo" (es. cancellazione arrivata nel frattempo) e si logga.
    Un errore dell'unione resta separato: si logga e si va avanti, la risposta della verifica
    (o del login) non cambia. I dati non uniti restano sul device, nulla si perde."""
    if not dev:
        return None
    try:
        esito = merge_device_su_utente(dev, user_id)
    except Exception:
        _log.exception("%s: unione device→account non riuscita (errore inatteso), utente %s; "
                       "verifica/login già completati, dati rimasti sul device.", dove, user_id)
        return "errore"
    if esito == "errore":
        _log.error("%s: unione device→account annullata per errore del database, utente %s; "
                   "verifica/login già completati, dati rimasti sul device.", dove, user_id)
    elif esito == "account_non_attivo":
        _log.warning("%s: unione device→account saltata, account %s non attivo dopo il commit "
                     "(cancellato o bloccato nel frattempo).", dove, user_id)
    return esito


@bp.route("/v1/auth/registra", methods=["POST"])
def registra():
    """AC2 — Registrazione: crea utente attivo=FALSE → email verifica → utente clicca → attivo=TRUE."""
    body = request.json or {}
    ip = ip_client()   # IP solo dal proxy fidato, mai X-Forwarded-For a sinistra (revisore 19/12)
    if not _check_rate_limit(ip):
        return jsonify({"errore":_err("troppi_tentativi", body.get("lang","it"))}), 429
    email = (body.get("email","")).strip().lower()
    password = body.get("password","")
    if not email or not password:
        return jsonify({"errore":_err("email_password_obbligatorie", body.get("lang","it"))}), 400
    if len(password) < 8:
        return jsonify({"errore":"password minimo 8 caratteri"}), 400
    if not DATABASE_URL:
        return jsonify({"errore":"database non disponibile"}), 503
    # Il link di verifica è ESSENZIALE: senza base URL corretta l'email è inutile.
    # Fail-loud PRIMA di creare l'account, così non restano utenti orfani senza email.
    base = _matter_base_url()
    if not base:
        return jsonify({"errore":"configurazione server incompleta: MATTER_BASE_URL mancante"}), 503
    try:
        import psycopg2, secrets as _sec
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute("""CREATE TABLE IF NOT EXISTS verifica_email (
            token TEXT PRIMARY KEY, email TEXT NOT NULL,
            ts TIMESTAMPTZ DEFAULT NOW(),
            scade TIMESTAMPTZ DEFAULT NOW() + INTERVAL '24 hours',
            usato BOOLEAN DEFAULT FALSE)""")
        cur.execute(
            "INSERT INTO utenti (email, password_h, attivo) VALUES (%s,%s,FALSE) RETURNING id",
            (email, _hash_pw(password))
        )
        user_id = cur.fetchone()[0]
        tok = _sec.token_urlsafe(32)
        cur.execute("INSERT INTO verifica_email (token,email) VALUES (%s,%s)", (tok, email))
        conn.commit(); cur.close(); _release_conn(conn)
        # evento funnel: signup (per il Galileo Control Panel). Difensivo, non blocca la registrazione.
        try:
            import oss
            _b = request.json or {}
            oss.funnel_write("signup", user_id=user_id, email=email,
                             utm_campaign=_b.get("utm_campaign"), utm_content=_b.get("utm_content"))
        except Exception:
            pass
        link = f"{base}/account?verifica={tok}"  # /account (FE nuovo) sa gestire ?verifica= ; /app (FE vecchio) no
        lang_reg = request.json.get("lang","it") if request.json else "it"
        if lang_reg == "en":
            _subj = "Confirm your email — Matter Lab"
            _btn  = "Activate my account"
            _p1   = "Welcome to <strong>Matter Lab</strong>."
            _p2   = "Confirm your email to activate your account:"
            _p3   = "Link valid for 24 hours."
            _txt  = f"Welcome to Matter Lab.\n\nConfirm email:\n{link}\n\nLink valid 24 hours."
            _msg  = "Account created. Check your email to activate it."
        elif lang_reg == "es":
            _subj = "Confirma tu email — Matter Lab"
            _btn  = "Activar mi cuenta"
            _p1   = "Bienvenido a <strong>Matter Lab</strong>."
            _p2   = "Confirma tu email para activar tu cuenta:"
            _p3   = "Enlace válido 24 horas."
            _txt  = f"Bienvenido a Matter Lab.\n\nConfirma email:\n{link}\n\nEnlace válido 24 horas."
            _msg  = "Cuenta creada. Revisa tu email para activarla."
        else:
            _subj = "Conferma la tua email — Matter Lab"
            _btn  = "Attiva il mio account"
            _p1   = "Benvenuto in <strong>Matter Lab</strong>."
            _p2   = "Conferma la tua email per attivare l'account:"
            _p3   = "Link valido 24 ore."
            _txt  = f"Benvenuto in Matter Lab.\n\nConferma email:\n{link}\n\nLink valido 24 ore."
            _msg  = "Account creato. Controlla la tua email per attivarlo."
        _invia_email_resend(
            to=email,
            subject=_subj,
            body_html=(
                f"<p style='font-family:sans-serif'>{_p1}</p>"
                f"<p style='font-family:sans-serif'>{_p2}</p>"
                f"<p><a href='{link}' style='background:#2C6E63;color:#fff;padding:12px 24px;"
                f"border-radius:8px;text-decoration:none;font-family:sans-serif;font-weight:600'>"
                f"{_btn}</a></p>"
                f"<p style='font-family:sans-serif;color:#999;font-size:13px'>{_p3}</p>"
            ),
            body_text=_txt
        )
        return jsonify({"ok":True,"messaggio":_msg,"verifica_richiesta":True})
    except Exception as e:
        lang_reg_fallback = (request.json or {}).get("lang","it")
        if "unique" in str(e).lower():
            return jsonify({"errore":_err("email_gia_registrata", lang_reg_fallback)}), 409
        return jsonify({"errore":_testo_errore(e)}), 500

_MSG_VERIFICA_NON_DISPONIBILE = {
    "it": "Conferma dell'email momentaneamente non disponibile. Il link resta valido: riprova più tardi.",
    "en": "Email confirmation is temporarily unavailable. Your link is still valid: please try again later.",
    "es": "La confirmación del email no está disponible por ahora. El enlace sigue siendo válido: inténtalo más tarde.",
}


def _colonna_bloccato_mancante(exc):
    """True se l'errore del db è 'colonna bloccato_il inesistente' (Postgres 42703)."""
    if getattr(exc, "pgcode", None) == "42703":
        return True
    t = str(exc).lower()
    return "bloccato_il" in t and "does not exist" in t


@bp.route("/v1/auth/verifica-email", methods=["POST"])
def verifica_email_route():
    """AC2b — Attiva account dal token email. Ritorna token sessione."""
    body = request.json or {}
    tok = (body.get("token","")).strip()
    if not tok or not DATABASE_URL:
        return jsonify({"errore":"token mancante"}), 400
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        # Consumo ATOMICO del link (revisore 19/12): un solo UPDATE ... WHERE usato=FALSE RETURNING.
        # Due richieste con lo stesso link: la seconda aspetta il lucchetto sulla riga, la ritrova
        # usata e riceve 400. Nella stessa transazione dell'attivazione: se poi si annulla (503),
        # il link torna valido.
        cur.execute(
            "UPDATE verifica_email SET usato=TRUE WHERE token=%s AND scade>NOW() AND usato=FALSE "
            "RETURNING email", (tok,)
        )
        row = cur.fetchone()
        if not row:
            cur.close(); _release_conn(conn)
            return jsonify({"errore":"Link non valido o scaduto. Registrati di nuovo."}), 400
        email = row[0]
        # Attiva SOLO un account non bloccato (utenti.bloccato_il, sql/B1_utenti_bloccato.sql).
        # attivo=FALSE vuol dire sia «email da verificare» sia «bloccato»: senza la colonna non
        # si distinguono, quindi se manca non si attiva nessuno (503) e il link resta valido.
        try:
            cur.execute("UPDATE utenti SET attivo=TRUE WHERE email=%s AND bloccato_il IS NULL "
                        "RETURNING id, piano", (email,))
        except Exception as e_col:
            if not _colonna_bloccato_mancante(e_col):
                raise
            try: conn.rollback()
            except Exception: pass
            cur.close(); _release_conn(conn)
            _log.error("verifica-email: colonna utenti.bloccato_il mancante (sql/B1_utenti_bloccato.sql "
                       "non eseguito): nessun account attivato.")
            _lang_503 = body.get("lang") or request.args.get("lang") or "it"
            return jsonify({"errore": _MSG_VERIFICA_NON_DISPONIBILE.get(
                _lang_503, _MSG_VERIFICA_NON_DISPONIBILE["it"])}), 503
        attivato = cur.fetchone()
        if not attivato:
            # account bloccato o non più esistente: link consumato, nessuna sessione, stesso
            # messaggio di un link non valido (non si rivela che l'account è bloccato).
            conn.commit(); cur.close(); _release_conn(conn)
            _log.warning("verifica-email: link valido ma account bloccato o inesistente, nessuna attivazione.")
            return jsonify({"errore":"Link non valido o scaduto. Registrati di nuovo."}), 400
        user_id, piano = attivato
        token_sess = _genera_token()
        cur.execute("INSERT INTO sessioni (token, user_id) VALUES (%s,%s)", (token_sess, user_id))
        _dev = request.headers.get("X-Device-Id","").strip()
        conn.commit(); cur.close(); _release_conn(conn)
        # Attivazione, link usato e sessione sono committati: solo ora l'unione col device
        # (revisore 19/12 notte). Un suo errore non tocca la verifica già completata.
        _unisci_dispositivo_dopo_commit(_dev, user_id, "verifica-email")
        # Invia email di benvenuto
        lang_w = request.args.get("lang","it")
        base_w = _matter_base_url()  # accessoria: se manca, loggato e saltata (vedi sotto)
        if lang_w == "en":
            _w_sub  = "Welcome to Matter Lab"
            _w_body = (
                f"<p style='font-family:sans-serif'>Your account is active. Welcome to <strong>Matter Lab</strong>.</p>"
                f"<p style='font-family:sans-serif'>Start with the phenomenon of the day in your discipline, "
                f"then explore the flavor network and ask questions in the chat.</p>"
                f"<p><a href='{base_w}/app' style='background:#2C6E63;color:#fff;padding:12px 24px;"
                f"border-radius:8px;text-decoration:none;font-family:sans-serif;font-weight:600'>Open Matter Lab</a></p>"
                f"<p style='font-family:sans-serif;color:#999;font-size:13px'>Science & Craft</p>"
            )
        elif lang_w == "es":
            _w_sub  = "Bienvenido a Matter Lab"
            _w_body = (
                f"<p style='font-family:sans-serif'>Tu cuenta está activa. Bienvenido a <strong>Matter Lab</strong>.</p>"
                f"<p style='font-family:sans-serif'>Empieza con el fenómeno del día en tu disciplina, "
                f"luego explora la red de sabores y haz preguntas en el chat.</p>"
                f"<p><a href='{base_w}/app' style='background:#2C6E63;color:#fff;padding:12px 24px;"
                f"border-radius:8px;text-decoration:none;font-family:sans-serif;font-weight:600'>Abrir Matter Lab</a></p>"
                f"<p style='font-family:sans-serif;color:#999;font-size:13px'>Science & Craft</p>"
            )
        else:
            _w_sub  = "Benvenuto in Matter Lab"
            _w_body = (
                f"<p style='font-family:sans-serif'>Il tuo account è attivo. Benvenuto in <strong>Matter Lab</strong>.</p>"
                f"<p style='font-family:sans-serif'>Inizia con il fenomeno del giorno nella tua disciplina, "
                f"poi esplora il flavor network e fai domande in chat.</p>"
                f"<p><a href='{base_w}/app' style='background:#2C6E63;color:#fff;padding:12px 24px;"
                f"border-radius:8px;text-decoration:none;font-family:sans-serif;font-weight:600'>Apri Matter Lab</a></p>"
                f"<p style='font-family:sans-serif;color:#999;font-size:13px'>Science & Craft</p>"
            )
        # L'account è già attivo: l'email di benvenuto è accessoria. Se la base URL
        # manca NON inviamo un link verso un host errato (meglio nessuna email) — il
        # guasto è già stato loggato da _matter_base_url(), non sparisce in silenzio.
        if base_w:
            try:
                _invia_email_resend(to=email, subject=_w_sub, body_html=_w_body)
            except Exception:
                pass  # non bloccare il login se l'email di benvenuto fallisce
        else:
            _log.warning("Email di benvenuto non inviata a %s: MATTER_BASE_URL mancante.", email)
        lang_conf = request.args.get("lang", request.json.get("lang","it") if request.json else "it")
        _conf_msg = {"en":"Email confirmed. Welcome to Matter Lab.", "es":"Email confirmado. Bienvenido a Matter Lab."}.get(lang_conf, "Email confermata. Benvenuto in Matter Lab.")
        return jsonify({"ok":True,"token":token_sess,"piano":piano or "free","messaggio":_conf_msg})
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)}), 500

@bp.route("/v1/auth/login", methods=["POST"])
def login():
    """AC2 — Login con email + password, restituisce token sessione."""
    body = request.json or {}
    ip = ip_client()   # IP solo dal proxy fidato, mai X-Forwarded-For a sinistra (revisore 19/12)
    if not _check_rate_limit(ip):
        return jsonify({"errore":_err("troppi_tentativi", body.get("lang","it"))}), 429
    email = (body.get("email","")).strip().lower()
    password = body.get("password","")
    if not email or not password:
        return jsonify({"errore":_err("email_password_obbligatorie", body.get("lang","it"))}), 400
    if not DATABASE_URL:
        return jsonify({"errore":"database non disponibile"}), 503
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute("SELECT id, password_h, piano FROM utenti WHERE email=%s AND attivo=TRUE",
                    (email,))
        row = cur.fetchone()
        if not row or not _verifica_pw(password, row[1]):
            cur.close(); _release_conn(conn)
            return jsonify({"errore":_err("credenziali_non_valide", body.get("lang","it"))}), 401
        user_id, stored_hash, piano = row
        # migrazione trasparente: se lo hash è ancora il vecchio SHA-256, al
        # primo login corretto lo rigeneriamo col KDF forte. Zero attrito utente.
        if _e_hash_legacy(stored_hash):
            try:
                cur.execute("UPDATE utenti SET password_h=%s WHERE id=%s",
                            (_hash_pw(password), user_id))
            except Exception:
                pass
        token = _genera_token()
        cur.execute("INSERT INTO sessioni (token, user_id) VALUES (%s,%s)", (token, user_id))
        _dev = request.headers.get("X-Device-Id","").strip()
        conn.commit(); cur.close(); _release_conn(conn)
        # merge stato-fenomeno dal device anonimo all'account, DOPO il commit della sessione
        _unisci_dispositivo_dopo_commit(_dev, user_id, "login")
        return jsonify({"token":token,"piano":piano})
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)}), 500

@bp.route("/v1/auth/reset-richiesta", methods=["POST"])
def reset_richiesta():
    """Passo 1: genera token e manda link via Resend.
    Risponde sempre uguale (non rivela se l'email esiste)."""
    body = request.json or {}
    ip = ip_client()   # IP solo dal proxy fidato, mai X-Forwarded-For a sinistra (revisore 19/12)
    if not _check_rate_limit(ip):
        return jsonify({"errore":"Troppi tentativi. Aspetta un minuto."}), 429
    email = (body.get("email","")).strip().lower()
    if not email or not DATABASE_URL:
        return jsonify({"ok":True,"messaggio":"Se l'email è registrata riceverai un link."})
    # Il link di reset è ESSENZIALE. Se la base URL manca, fail-loud con 503: è un
    # guasto di configurazione indipendente dall'email (il controllo avviene PRIMA di
    # cercare l'utente, quindi non rivela se l'email è registrata).
    base = _matter_base_url()
    if not base:
        return jsonify({"errore":"configurazione server incompleta: MATTER_BASE_URL mancante"}), 503
    try:
        import psycopg2, secrets as _sec
        conn = _get_conn()
        cur = conn.cursor()
        # Prima istruzione, con lucchetto fino al commit (verifica finale #790): con la
        # cancellazione dell'account in corso si aspetta e poi la riga non c'è → nessun
        # reset_token con l'email dell'account cancellato, nessun link inviato.
        cur.execute("SELECT id FROM utenti WHERE email=%s AND attivo=TRUE FOR KEY SHARE", (email,))
        if cur.fetchone():
            cur.execute("""CREATE TABLE IF NOT EXISTS reset_token (
                token TEXT PRIMARY KEY,
                email TEXT NOT NULL,
                ts    TIMESTAMPTZ DEFAULT NOW(),
                scade TIMESTAMPTZ DEFAULT NOW() + INTERVAL '1 hour',
                usato BOOLEAN DEFAULT FALSE)""")
            tok = _sec.token_urlsafe(32)
            cur.execute("INSERT INTO reset_token (token,email) VALUES (%s,%s)", (tok, email))
            conn.commit()
            link = f"{base}/account?reset={tok}"  # /account (FE nuovo) sa gestire ?reset= ; /app (FE vecchio) no
            esito = _invia_email_resend_esito(
                to=email,
                subject="Reimposta la tua password — Matter",
                body_html=(f"<p>Hai richiesto il reset della password di Matter.</p>"
                           f"<p><a href='{link}'>Clicca qui per reimpostare la password</a></p>"
                           f"<p>Il link scade tra 1 ora.</p>"),
                body_text=f"Reset password Matter:\n{link}\n\nIl link scade tra 1 ora."
            )
        else:
            esito = {"esito": "nessun_utente"}  # email non registrata o account non attivo
        cur.close(); _release_conn(conn)
    except Exception as e:
        # solo il TIPO d'errore: il messaggio potrebbe contenere l'email (es. errori del DB)
        esito = {"esito": "errore_interno", "categoria": type(e).__name__}
    _registra_esito_reset(esito)
    return jsonify({"ok":True,"messaggio":"Se l'email è registrata riceverai un link."})


def _registra_esito_reset(esito):
    """Una riga di log per ogni richiesta di reset: in app_logs (/admin/logs) e nel log
    del processo. Solo campi tecnici scelti qui (mai email, token, link, testo del
    provider, id utente) + un identificativo casuale per collegare le due righe.
    inviata / nessun_utente = INFO; tutto il resto = ERROR (finisce tra gli errori
    del pannello: una mail di reset che non parte va vista)."""
    rid = secrets.token_hex(6)
    parti = ["reset_richiesta"]
    for campo in ("esito", "provider", "codice", "categoria", "errore_provider"):
        if esito.get(campo) not in (None, ""):
            parti.append(f"{campo}={_solo_sigla(esito[campo])}")
    parti.append(f"rid={rid}")
    msg = " ".join(parti)
    livello = "INFO" if esito.get("esito") in ("inviata", "nessun_utente") else "ERROR"
    if livello == "INFO":
        _log.info(msg)
    else:
        _log.error(msg)
    try:
        import oss
        oss.log_write(livello, "/v1/auth/reset-richiesta", None, msg, None, None)
    except Exception:
        _log.error("reset_richiesta log_write non riuscito rid=%s", rid)

@bp.route("/v1/auth/reset-conferma", methods=["POST"])
def reset_conferma():
    """Passo 2: token dal link + nuova password."""
    body = request.json or {}
    tok = (body.get("token","")).strip()
    nuova_pw = body.get("password","")
    if not tok or not nuova_pw:
        return jsonify({"errore":"token e password obbligatori"}), 400
    if len(nuova_pw) < 8:
        return jsonify({"errore":"password minimo 8 caratteri"}), 400
    if not DATABASE_URL:
        return jsonify({"errore":"database non disponibile"}), 503
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute("SELECT email FROM reset_token WHERE token=%s AND scade>NOW() AND usato=FALSE", (tok,))
        row = cur.fetchone()
        if not row:
            cur.close(); _release_conn(conn)
            return jsonify({"errore":"Link non valido o scaduto. Richiedine uno nuovo."}), 400
        email = row[0]
        cur.execute("UPDATE utenti SET password_h=%s WHERE email=%s", (_hash_pw(nuova_pw), email))
        cur.execute("UPDATE reset_token SET usato=TRUE WHERE token=%s", (tok,))
        cur.execute("DELETE FROM sessioni WHERE user_id=(SELECT id FROM utenti WHERE email=%s)", (email,))
        conn.commit(); cur.close(); _release_conn(conn)
        return jsonify({"ok":True,"messaggio":"Password aggiornata. Puoi fare login con la nuova password."})
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)}), 500

@bp.route("/v1/auth/cancella-account", methods=["DELETE"])
def cancella_account():
    """Self-service GDPR: cancella o anonimizza le righe legate all'account
    (cancellazione_account.cancella_dati_account), in una sola transazione; la riga in utenti
    si cancella. Richiede token attivo + conferma password. L'utente è solo quello del token:
    id, email o device_id nel corpo della richiesta vengono ignorati. `lang` (it|en|es) sceglie
    la lingua dei testi. Specifica: docs/sprint5/SPEC-CANCELLAZIONE-ACCOUNT.md."""
    from cancellazione_account import cancella_dati_account, testo
    body = request.get_json(silent=True) or {}
    lang = body.get("lang")
    token = request.headers.get("Authorization","").replace("Bearer ","")
    user_id = _utente_da_token(token)
    if not user_id:
        return jsonify({"errore": testo("autenticazione", lang)}), 401
    password = body.get("password","")
    if not password:
        return jsonify({"errore": testo("password_mancante", lang)}), 400
    if not DATABASE_URL:
        return jsonify({"errore": testo("db", lang)}), 503
    conn = None
    try:
        conn = _get_conn()
        conn.rollback()   # transazione pulita: tutto quello che segue si conferma o si annulla insieme
        cur = conn.cursor()
        cur.execute("SELECT password_h FROM utenti WHERE id=%s AND attivo=TRUE", (user_id,))
        row = cur.fetchone()
        if not row or not _verifica_pw(password, row[0]):
            conn.rollback(); cur.close()
            return jsonify({"errore": testo("password_errata", lang)}), 401
        conti = cancella_dati_account(cur, user_id)
        conn.commit(); cur.close()
        _log.info("cancella-account: righe toccate per tabella %s", conti)
        return jsonify({"ok": True, "messaggio": testo("ok", lang)})
    except Exception:
        _log.exception("cancella-account: errore, annullo tutto")
        try:
            if conn is not None:
                conn.rollback()
        except Exception:
            pass
        return jsonify({"errore": testo("errore", lang)}), 500
    finally:
        if conn is not None:
            _release_conn(conn)
