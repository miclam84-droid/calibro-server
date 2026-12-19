# ============================================================
# cancellazione_account.py — «Cancella account» che cancella davvero.
#
# Riferimento: docs/sprint3/SPEC-CONSERVAZIONE-90-GIORNI.md (inventario §2, punto 8 del §5).
# Prima di questa modifica DELETE /v1/auth/cancella-account rispondeva «I tuoi dati sono
# stati rimossi» ma toccava solo utenti (email e password) e sessioni.
#
# Regole:
#  - l'utente è SOLO quello del token (lo decide la rotta): qui arriva un id già verificato;
#    email e token di sessione si leggono dal database, mai dalla richiesta;
#  - tutto in UNA transazione, sulla connessione del chiamante: questa funzione non fa
#    commit né rollback. Se un passo fallisce l'eccezione sale e il chiamante annulla tutto;
#  - nessun DDL: una tabella (o colonna) che in questo database non esiste viene saltata
#    (per esempio `conversazioni`, che in produzione nasce al primo uso, o
#    `menu.proprietario` prima di G1);
#  - per ogni tabella: CANCELLA la riga, oppure ANONIMIZZA (svuota le colonne che
#    identificano e tiene i numeri), come nella spec. Vedi ELENCO_DECISIONI.
# ============================================================
import secrets

# Tabelle i cui dati appartengono a un "dispositivo" (device_id). Non si possono collegare
# all'account dal token, TRANNE quando il frontend ha usato il token di sessione come
# device_id (fallback `matter_device_id || matter_token` in molte pagine): quei valori si
# riconoscono confrontandoli con i token dell'utente letti dalla tabella `sessioni`.
TABELLE_DISPOSITIVO = (
    "misure_salvate", "ricette_salvate", "chat_salvate", "esperimenti_completati",
    "esperimenti_utente", "utente_quiz", "profili", "ricette_pubbliche", "gen_cap",
    "_backup_mig_chat", "_backup_mig_misure", "_backup_mig_ricette",
)

# Tabelle con chiave (chiave_tipo, chiave): per un utente loggato chiave_tipo='user' e
# chiave = id utente come testo (routes/stato.py, _chiave_utente).
TABELLE_CHIAVE_UTENTE = ("quaderno_record", "stato_fenomeni", "misure_banco", "verifiche_proprieta")

# Contatori giornalieri con colonna `account` (valore mandato dal client: device_id o,
# in mancanza, il token di sessione). Si cancellano le righe il cui account è un token
# dell'utente.
TABELLE_ACCOUNT = ("assistente_uso", "quota_account", "quota_turni")

# Promemoria leggibile (va nel corpo della PR e nei test): cosa succede a ogni tabella.
ELENCO_DECISIONI = {
    "log_domande": "supporto → CANCELLA (testo libero); altri tipi → ANONIMIZZA "
                   "(user_id, feedback_nota, domanda tranne nodo/calcolo = NULL)",
    "conversazioni": "CANCELLA",
    "esperimenti": "CANCELLA",
    "quaderno_record": "CANCELLA", "stato_fenomeni": "CANCELLA",
    "misure_banco": "CANCELLA", "verifiche_proprieta": "CANCELLA",
    "menu": "CANCELLA i menu con proprietario 'u:<id>'",
    "trial_chat": "CANCELLA (user_id dell'account o device_id = token dell'utente)",
    "trial_uso": "CANCELLA",
    "app_logs": "CANCELLA",
    "funnel_eventi": "ANONIMIZZA (email, user_id, meta = NULL)",
    "ai_usage_log": "ANONIMIZZA (user_id = NULL)",
    "verifica_email": "CANCELLA", "reset_token": "CANCELLA", "sso_tokens": "CANCELLA",
    "dispositivo (device_id = token)": "CANCELLA",
    "assistente_uso/quota_account/quota_turni (account = token)": "CANCELLA",
    "sessioni": "CANCELLA",
    "utenti": "ANONIMIZZA (email finta, password 'DELETED', attivo FALSE, profilo_sensoriale NULL)",
    "stripe_events": "TIENI (spec §2.4: riconciliazione dei pagamenti; solo id evento e id utente)",
}


def _colonne_presenti(cur, tabelle):
    """{tabella: set(colonne)} per le tabelle che esistono nello schema corrente.
    Una sola lettura del catalogo, dentro la stessa transazione."""
    cur.execute(
        "SELECT table_name, column_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name = ANY(%s)",
        (list(tabelle),))
    presenti = {}
    for tabella, colonna in cur.fetchall() or []:
        presenti.setdefault(tabella, set()).add(colonna)
    return presenti


def cancella_dati_account(cur, user_id):
    """Cancella o anonimizza tutte le righe legate all'account `user_id`.

    `user_id` deve venire dal token (la rotta lo verifica prima). Restituisce
    {passo: righe toccate}. Non fa commit/rollback: lo fa il chiamante."""
    uid = str(int(user_id))   # sempre un intero: niente stringhe libere nelle query
    conti = {}

    tutte = (["utenti", "sessioni", "log_domande", "conversazioni", "esperimenti", "menu",
              "trial_chat", "trial_uso", "app_logs", "funnel_eventi", "ai_usage_log",
              "verifica_email", "reset_token", "sso_tokens"]
             + list(TABELLE_CHIAVE_UTENTE) + list(TABELLE_DISPOSITIVO) + list(TABELLE_ACCOUNT))
    col = _colonne_presenti(cur, tutte)

    def ha(tabella, *colonne):
        return tabella in col and all(c in col[tabella] for c in colonne)

    def esegui(passo, sql, params):
        cur.execute(sql, params)
        conti[passo] = max(cur.rowcount or 0, 0)

    # 0) Dati letti dal database (mai dalla richiesta): email dell'account e token di sessione.
    cur.execute("SELECT email FROM utenti WHERE id = %s FOR UPDATE", (int(uid),))
    riga = cur.fetchone()
    if not riga:
        raise LookupError("utente non trovato")
    email = (riga[0] or "").strip().lower()
    token = []
    if ha("sessioni", "token", "user_id"):
        cur.execute("SELECT token FROM sessioni WHERE user_id = %s", (int(uid),))
        token = [r[0] for r in (cur.fetchall() or []) if r and r[0]]

    # 1) log_domande — supporto: testo libero, non si anonimizza in modo affidabile → CANCELLA.
    #    Altri tipi: ANONIMIZZA come la regola dei 90 giorni (spec §2.1 righe 1-3).
    if ha("log_domande", "user_id", "tipo"):
        esegui("log_domande (supporto, cancellate)",
               "DELETE FROM log_domande WHERE user_id::text = %s AND tipo = 'supporto'", (uid,))
        svuota = ["user_id = NULL"]
        if "feedback_nota" in col["log_domande"]:
            svuota.append("feedback_nota = NULL")
        if "domanda" in col["log_domande"]:
            svuota.append("domanda = CASE WHEN tipo IN ('nodo', 'calcolo') THEN domanda ELSE NULL END")
        esegui("log_domande (altri tipi, anonimizzate)",
               f"UPDATE log_domande SET {', '.join(svuota)} WHERE user_id::text = %s", (uid,))

    # 2) Contenuti dell'account (spec §2.3: «restano finché l'utente li tiene o cancella
    #    l'account») → CANCELLA.
    if ha("conversazioni", "user_id"):
        esegui("conversazioni", "DELETE FROM conversazioni WHERE user_id::text = %s", (uid,))
    if ha("esperimenti", "user_id"):
        esegui("esperimenti", "DELETE FROM esperimenti WHERE user_id::text = %s", (uid,))
    for t in TABELLE_CHIAVE_UTENTE:
        if ha(t, "chiave_tipo", "chiave"):
            esegui(t, f"DELETE FROM {t} WHERE chiave_tipo = 'user' AND chiave = %s", (uid,))
    if ha("menu", "proprietario"):
        esegui("menu", "DELETE FROM menu WHERE proprietario = %s", ("u:" + uid,))

    # 3) Registri con identificativi (spec §2.1 righe 4, 5, 10) → CANCELLA.
    if ha("trial_chat", "user_id"):
        if token and "device_id" in col["trial_chat"]:
            esegui("trial_chat",
                   "DELETE FROM trial_chat WHERE user_id::text = %s OR device_id = ANY(%s)",
                   (uid, token))
        else:
            esegui("trial_chat", "DELETE FROM trial_chat WHERE user_id::text = %s", (uid,))
    if ha("trial_uso", "user_id"):
        esegui("trial_uso", "DELETE FROM trial_uso WHERE user_id::text = %s", (uid,))
    if ha("app_logs", "user_id"):
        esegui("app_logs", "DELETE FROM app_logs WHERE user_id::text = %s", (uid,))

    # 4) Funnel e costi AI: si tengono i numeri, si toglie chi (spec §2.1 riga 9, §2.4).
    if ha("funnel_eventi", "user_id", "email"):
        svuota = ["email = NULL", "user_id = NULL"]
        if "meta" in col["funnel_eventi"]:
            svuota.append("meta = NULL")
        if email:
            esegui("funnel_eventi",
                   f"UPDATE funnel_eventi SET {', '.join(svuota)} "
                   "WHERE user_id::text = %s OR lower(email) = %s", (uid, email))
        else:
            esegui("funnel_eventi",
                   f"UPDATE funnel_eventi SET {', '.join(svuota)} WHERE user_id::text = %s", (uid,))
    if ha("ai_usage_log", "user_id"):
        esegui("ai_usage_log", "UPDATE ai_usage_log SET user_id = NULL WHERE user_id::text = %s", (uid,))

    # 5) Token legati all'email (spec §2.2 righe 12-14) → CANCELLA.
    if email:
        for t in ("verifica_email", "reset_token", "sso_tokens"):
            if ha(t, "email"):
                esegui(t, f"DELETE FROM {t} WHERE lower(email) = %s", (email,))

    # 6) Righe "di dispositivo" e contatori il cui identificativo è un token dell'utente.
    if token:
        for t in TABELLE_DISPOSITIVO:
            if ha(t, "device_id"):
                esegui(t, f"DELETE FROM {t} WHERE device_id = ANY(%s)", (token,))
        for t in TABELLE_ACCOUNT:
            if ha(t, "account"):
                esegui(t, f"DELETE FROM {t} WHERE account = ANY(%s)", (token,))

    # 7) Sessioni (dopo aver usato i token) e infine l'account.
    if ha("sessioni", "user_id"):
        esegui("sessioni", "DELETE FROM sessioni WHERE user_id = %s", (int(uid),))
    # utenti: la riga resta come segnaposto anonimo (spec §2.2 riga 15: gli account cancellati
    # si riconoscono da password_h = 'DELETED' e restano perché l'id compare in altre tabelle,
    # per esempio stripe_events). Dopo questo passo non contiene più dati della persona.
    svuota = ["email = %s", "password_h = 'DELETED'", "attivo = FALSE"]
    if "profilo_sensoriale" in col.get("utenti", set()):
        svuota.append("profilo_sensoriale = NULL")
    anon = f"deleted_{secrets.token_hex(8)}@matter.deleted"
    esegui("utenti (anonimizzata)",
           f"UPDATE utenti SET {', '.join(svuota)} WHERE id = %s", (anon, int(uid)))
    return conti
