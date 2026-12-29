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
#  - Decisioni del revisore 19/12 notte: la riga in `utenti` si CANCELLA (non resta un
#    segnaposto), log_domande si ANONIMIZZA, stripe_events.user_id = NULL. Specifica finale:
#    docs/sprint5/SPEC-CANCELLAZIONE-ACCOUNT.md (fuori dal repo, nel pacchetto del revisore).
#  - Vincoli verso utenti(id): il codice conosce solo sessioni.user_id (auth.py). Se nel
#    database c'è un altro vincolo verso utenti, si annulla tutto PRIMA di toccare le righe
#    (meglio un 500 chiaro nel log che un riferimento appeso o una cascata non prevista).
# ============================================================
import re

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
# chiave = id utente come testo (routes/stato.py, _chiave_utente). Si cancellano anche le
# righe con chiave_tipo='device' e chiave = un token dell'utente: /admin/migra-quaderno
# (routes/admin_migra_quaderno.py) copia misure/ricette/chat salvate in quaderno_record con
# chiave = device_id così com'è, quindi anche il token usato come device_id.
TABELLE_CHIAVE_UTENTE = ("quaderno_record", "stato_fenomeni", "misure_banco", "verifiche_proprieta")

# Copie intere di quaderno_record fatte da /admin/migra-quaderno prima di scrivere
# (nome "_backup_mig_quaderno_record_AAAAMMGG_HHMMSS", uno per ogni esecuzione): contengono
# le stesse righe dell'utente, quindi si puliscono con la stessa regola. Il nome viene dal
# catalogo e passa solo se corrisponde esattamente a questo schema.
_RE_COPIA_QUADERNO = re.compile(r"_backup_mig_quaderno_record_\d{8}_\d{6}")

# Contatori giornalieri con colonna `account` (valore mandato dal client: device_id o,
# in mancanza, il token di sessione). Si cancellano le righe il cui account è un token
# dell'utente.
TABELLE_ACCOUNT = ("assistente_uso", "quota_account", "quota_turni")

# Collegamenti Matter–Cifra (D0 M2, collegamento.py): nessuna chiave esterna verso utenti, quindi
# vanno cancellati qui. Prima il lucchetto sui collegamenti dell'account in ordine di id (lo stesso
# ordine di revoca e rinnovo: niente stallo con un rinnovo in corso).
TABELLE_COLLEGAMENTO = ("collegamento", "collegamento_token", "collegamento_richiesta",
                        "collegamento_accessi", "collegamento_limiti", "collegamento_avviso_reset")

# HACCP T1 (sql/haccp_t1_locale.sql, routes/persone_locale.py): nessuna chiave esterna verso utenti.
# Decisione M8 del titolare: il locale e i suoi registri restano al locale anche se una persona
# cancella l'account; dell'account si tolgono i riferimenti (id) e gli inviti aperti alla sua email.
# Revisione interna #873 (P1): la cancellazione è una delle operazioni che possono togliere un
# titolare, quindi prende lo STESSO lucchetto delle rotte (righe dei locali FOR UPDATE, in ordine di
# id, persone_locale.blocca_locali) PRIMA di toccare le appartenenze, e controlla l'invariante lì.
# DECISIONE DEL TITOLARE 28/12 (regola 4): l'unico titolare di un locale aperto NON può cancellare l'account
# (UltimoTitolareLocale → 409 con il testo «ultimo_titolare»): prima nomina un altro titolare o
# chiude il locale (POST /v1/locali/<id>/chiudi).
TABELLE_LOCALE = ("locale", "locale_membro", "locale_invito", "locale_limiti")

# Promemoria leggibile (va nel corpo della PR e nei test): cosa succede a ogni tabella.
ELENCO_DECISIONI = {
    "log_domande": "supporto → CANCELLA (testo libero); altri tipi → ANONIMIZZA "
                   "(user_id, feedback_nota, domanda tranne nodo/calcolo = NULL)",
    "conversazioni": "CANCELLA",
    "esperimenti": "CANCELLA",
    "quaderno_record": "CANCELLA (chiave_tipo 'user' = id; 'device' = token dell'utente)",
    "stato_fenomeni": "CANCELLA (come quaderno_record)",
    "misure_banco": "CANCELLA (come quaderno_record)",
    "verifiche_proprieta": "CANCELLA (come quaderno_record)",
    "_backup_mig_quaderno_record_<data>_<ora>": "CANCELLA (copie di quaderno_record, stessa regola)",
    "menu": "CANCELLA i menu con proprietario 'u:<id>'",
    "trial_chat": "CANCELLA (user_id dell'account o device_id = token dell'utente)",
    "trial_uso": "CANCELLA",
    "app_logs": "CANCELLA",
    "funnel_eventi": "ANONIMIZZA (email, user_id, meta = NULL)",
    "ai_usage_log": "ANONIMIZZA (user_id = NULL)",
    "verifica_email": "CANCELLA", "reset_token": "CANCELLA", "sso_tokens": "CANCELLA",
    "dispositivo (device_id = token)": "CANCELLA",
    "assistente_uso/quota_account/quota_turni (account = token)": "CANCELLA",
    "stripe_events": "ANONIMIZZA (user_id = NULL; restano event_id, event_type, ts per non "
                     "elaborare due volte lo stesso evento Stripe)",
    "collegamento": "CANCELLA i collegamenti dell'account con Cifra (D0 M2); i token muoiono con loro",
    "collegamento_token": "CANCELLA (token dei collegamenti dell'account: Cifra riceve 401 alla chiamata dopo)",
    "collegamento_richiesta": "CANCELLA (confermate dall'account o legate ai suoi collegamenti)",
    "collegamento_accessi": "ANONIMIZZA (collegamento_id, impronta, risorsa_id, ip_hmac = NULL; restano "
                            "data, categoria, endpoint, esito, codice, durata)",
    "collegamento_limiti": "CANCELLA i contatori dei collegamenti dell'account",
    "collegamento_avviso_reset": "CANCELLA (avviso dopo il reset della password, riserve di M2)",
    "locale": "RESTA al locale (M8); creato_da e chiuso_da = NULL. Prima: lucchetto sui locali dell'account "
              "(in ordine di id); se è l'unico titolare di un locale aperto la cancellazione si ferma (409)",
    "locale_membro": "ANONIMIZZA: appartenenze attive chiuse (stato account_cancellato, al = ora), "
                     "user_id e chiuso_da = NULL; restano locale, ruolo e date (M8)",
    "locale_invito": "CANCELLA gli inviti aperti all'email dell'account (HMAC con HACCP_LOCALE_CHIAVE e, in "
                     "rotazione, con la precedente) e gli inviti scaduti di tutti; REVOCA gli inviti aperti "
                     "creati dall'account; creato_da e usato_da = NULL negli altri",
    "locale_limiti": "CANCELLA i contatori dell'account (azione, crea, accetta, foto)",
    "sessioni": "CANCELLA",
    "utenti": "CANCELLA la riga (per ultima, dopo sessioni)",
}

# Tabelle con un vincolo verso utenti(id) che questo modulo gestisce (cancellate prima di utenti).
VINCOLI_GESTITI = {"sessioni"}

# Testi mostrati all'utente (risposta della rotta). Dicono cosa viene cancellato e cosa NO.
# Revisore 19/12 sera: la cancellazione dell'app NON è una cancellazione universale. Il testo
# nomina le copie di sicurezza (cifrate: 90 giorni, artifact di copia-db.yml; sul volume: gli
# ultimi BACKUP_KEEP dump, quindi senza una data fissa) e i servizi esterni (Stripe, Cifra,
# Resend, Railway), senza inventare durate che non conosciamo.
MESSAGGI = {
    "it": {
        "ok": ("Account cancellato. Abbiamo cancellato: email e password, le sessioni aperte, il Quaderno "
               "dell'account (appunti, ricette, prezzi del listino e le altre voci salvate da collegato o "
               "spostate sull'account con il tuo sì), le misure della Memoria del banco, i menu (i loro link e QR smettono di funzionare), le conversazioni salvate e le "
               "richieste di supporto. Le statistiche d'uso restano, ma senza il tuo nome, la tua email e i "
               "tuoi testi. NON abbiamo cancellato: 1) l'abbonamento a pagamento, se ne hai uno: va disdetto "
               "a parte su Stripe, altrimenti l'addebito continua; 2) quello che sta su un dispositivo e non "
               "sull'account: i dati salvati senza account (per esempio voci del Quaderno scritte senza accedere "
               "e lasciate sul telefono, non spostate sull'account, misure, ricette o profilo pubblicati senza "
               "accedere): restano. Per "
               "l'uno e l'altro scrivi a privacy@matterlab.app. Questa cancellazione riguarda il database di "
               "Matter e non arriva dappertutto: 3) le copie di sicurezza: quelle cifrate si cancellano da sole "
               "entro 90 giorni, le altre copie sul server restano finché non vengono sostituite da copie più "
               "nuove (non c'è una data fissa); 4) quello che conservano altri servizi: Stripe (pagamenti), "
               "Cifra (se ci sei entrato con questo account), Resend (le email inviate, comprese le richieste di "
               "supporto arrivate alla nostra casella), Railway (registri del server). Lì i dati restano per i "
               "tempi di quei servizi e degli obblighi di legge: per chiederne la cancellazione scrivi a "
               "privacy@matterlab.app. Se facevi parte di un locale in Matter, il locale e le sue registrazioni "
               "restano al locale, che deve conservarle: lì il tuo account non compare più."),
        "ultimo_titolare": ("Sei l'unico titolare di un locale in Matter (Account → Persone): l'account non è "
                            "stato cancellato e nessun dato è stato toccato. Prima nomina titolare un'altra persona "
                            "del locale, oppure chiudi il locale; poi potrai cancellare l'account."),
        "errore": ("Non è stato possibile cancellare l'account: nessun dato è stato cancellato. "
                   "Riprova tra poco o scrivi a privacy@matterlab.app."),
        "autenticazione": "autenticazione richiesta",
        "password_mancante": "inserisci la password per confermare",
        "password_errata": "password non corretta",
        "db": "database non disponibile",
    },
    "en": {
        "ok": ("Account deleted. We have deleted: your email and password, open sessions, the account's "
               "Notebook (notes, recipes, price list and the other entries saved while signed in or moved to "
               "the account with your yes), Bench memory measurements, menus (their links and QR codes stop working), saved conversations and support "
               "requests. Usage statistics remain, but without your name, your email or your texts. We have NOT "
               "deleted: 1) your paid subscription, if you have one: cancel it separately on Stripe, otherwise "
               "you will keep being charged; 2) what is on a device and not on the account: data saved "
               "without an account (for example Notebook entries written without signing in and "
               "left on the phone, not moved to the account, measurements, recipes or a profile published without signing "
               "in): it remains. For either, "
               "write to privacy@matterlab.app. This deletion covers the Matter database and does not reach "
               "everywhere: 3) backups: encrypted backups are deleted automatically within 90 days, other backups "
               "on the server remain until they are replaced by newer ones (there is no fixed date); 4) what other "
               "services keep: Stripe (payments), Cifra (if you signed in to it with this account), Resend (emails "
               "sent, including support requests that reached our inbox), Railway (server logs). There the data "
               "remains for those services' own periods and for legal obligations: to ask for its deletion, write "
               "to privacy@matterlab.app. If you were a member of a business in Matter, the business and its "
               "records stay with the business, which must keep them: your account no longer appears there."),
        "ultimo_titolare": ("You are the only owner of a business in Matter (Account → People): the account was "
                            "not deleted and no data was touched. First make another person in the business an "
                            "owner, or close the business; then you can delete the account."),
        "errore": ("The account could not be deleted: no data has been deleted. "
                   "Try again shortly or write to privacy@matterlab.app."),
        "autenticazione": "authentication required",
        "password_mancante": "enter your password to confirm",
        "password_errata": "wrong password",
        "db": "database not available",
    },
    "es": {
        "ok": ("Cuenta eliminada. Hemos eliminado: tu email y contraseña, las sesiones abiertas, el Cuaderno "
               "de la cuenta (notas, recetas, lista de precios y las demás entradas guardadas con la sesión "
               "iniciada o pasadas a la cuenta con tu sí), las mediciones de la Memoria de la mesa, los menús (sus enlaces y códigos QR dejan de funcionar), las conversaciones "
               "guardadas y las solicitudes de soporte. Las estadísticas de uso se mantienen, pero sin tu "
               "nombre, tu email ni tus textos. NO hemos eliminado: 1) la suscripción de pago, si tienes una: "
               "hay que cancelarla aparte en Stripe, si no el cobro continúa; 2) lo que está en un "
               "dispositivo y no en la cuenta: los datos guardados sin cuenta (por ejemplo entradas del Cuaderno "
               "escritas sin iniciar sesión y dejadas en el teléfono, no pasadas a la cuenta, mediciones, "
               "recetas o perfil publicados sin iniciar sesión): se mantienen. Para ambas cosas escribe a privacy@matterlab.app. Esta eliminación afecta a la "
               "base de datos de Matter y no llega a todas partes: 3) las copias de seguridad: las cifradas se "
               "borran solas en un plazo de 90 días, las demás copias en el servidor se mantienen hasta que se "
               "sustituyen por copias más nuevas (no hay una fecha fija); 4) lo que conservan otros servicios: "
               "Stripe (pagos), Cifra (si entraste con esta cuenta), Resend (los emails enviados, incluidas las "
               "solicitudes de soporte que llegaron a nuestro buzón), Railway (registros del servidor). Allí los "
               "datos se mantienen durante los plazos de esos servicios y de las obligaciones legales: para pedir "
               "su eliminación escribe a privacy@matterlab.app. Si formabas parte de un local en Matter, el local "
               "y sus registros se quedan en el local, que debe conservarlos: allí tu cuenta ya no aparece."),
        "ultimo_titolare": ("Eres el único titular de un local en Matter (Cuenta → Personas): la cuenta no se ha "
                            "eliminado y no se ha tocado ningún dato. Primero nombra titular a otra persona del "
                            "local, o cierra el local; después podrás eliminar la cuenta."),
        "errore": ("No se ha podido eliminar la cuenta: no se ha eliminado ningún dato. "
                   "Inténtalo de nuevo en un momento o escribe a privacy@matterlab.app."),
        "autenticazione": "autenticación requerida",
        "password_mancante": "introduce tu contraseña para confirmar",
        "password_errata": "contraseña incorrecta",
        "db": "base de datos no disponible",
    },
}


def testo(chiave, lang=None):
    """Testo per l'utente nella lingua richiesta (it, en, es; altrimenti it)."""
    lang = (lang or "").strip().lower() if isinstance(lang, str) else ""
    return MESSAGGI.get(lang, MESSAGGI["it"])[chiave]


class VincoloNonGestito(RuntimeError):
    """Nel database c'è un vincolo verso utenti(id) da una tabella che questo modulo non gestisce."""


class UltimoTitolareLocale(RuntimeError):
    """L'account è l'unico titolare attivo di almeno un locale aperto (HACCP T1): la cancellazione si
    ferma prima di toccare qualsiasi riga. Decisione del titolare 28/12, regola 4 (vedi TABELLE_LOCALE)."""

    def __init__(self, locali):
        super().__init__("unico titolare di %d locale/i" % len(locali))
        self.locali = list(locali)


def _blocca_locali_e_controlla(cur, uid, col):
    """Revisione interna #873 (P1): lucchetto comune dell'invariante «almeno un titolare» sui locali
    in cui l'account è membro attivo o che cita (creato_da, chiuso_da), in ordine di id, poi il
    controllo: unico titolare di un locale aperto → UltimoTitolareLocale. Chiamata subito dopo il
    lucchetto su utenti (nessuno può più aggiungere appartenenze a questo account: le scritture
    dell'account passano da auth.blocca_account, FOR KEY SHARE sulla stessa riga)."""
    if not ("locale" in col and {"id", "creato_da", "chiuso_il", "chiuso_da"} <= col["locale"]
            and "locale_membro" in col and {"locale_id", "user_id", "stato", "ruolo"} <= col["locale_membro"]):
        return
    cur.execute("SELECT locale_id FROM locale_membro WHERE user_id = %s AND stato = 'attivo' "
                "UNION SELECT id FROM locale WHERE creato_da = %s OR chiuso_da = %s", (int(uid), int(uid), int(uid)))
    ids = [r[0] for r in (cur.fetchall() or [])]
    from routes.persone_locale import blocca_locali
    bloccati = blocca_locali(cur, ids)
    if not bloccati:
        return
    # dopo il lucchetto: fotografia nuova (READ COMMITTED), vede i cambi di chi aveva il lucchetto prima
    cur.execute("SELECT m.locale_id FROM locale_membro m JOIN locale l ON l.id = m.locale_id AND l.chiuso_il IS NULL "
                "WHERE m.user_id = %s AND m.stato = 'attivo' AND m.ruolo = 'titolare_osa' AND m.locale_id = ANY(%s) "
                "AND NOT EXISTS (SELECT 1 FROM locale_membro a WHERE a.locale_id = m.locale_id AND a.stato = 'attivo' "
                "AND a.ruolo = 'titolare_osa' AND a.user_id <> m.user_id) ORDER BY m.locale_id",
                (int(uid), bloccati))
    soli = [r[0] for r in (cur.fetchall() or [])]
    if soli:
        raise UltimoTitolareLocale(soli)


def _vincoli_verso_utenti(cur):
    """Nomi delle tabelle con una chiave esterna verso utenti (catalogo di Postgres, sola lettura)."""
    cur.execute("SELECT DISTINCT conrelid::regclass::text FROM pg_constraint "
                "WHERE contype = 'f' AND confrelid = 'utenti'::regclass")
    return {str(r[0]).split(".")[-1].strip('"') for r in (cur.fetchall() or []) if r and r[0]}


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


def _copie_quaderno(cur):
    """Nomi delle copie di quaderno_record (vedi _RE_COPIA_QUADERNO) con chiave_tipo e chiave,
    nello schema corrente. Sola lettura del catalogo."""
    cur.execute(
        "SELECT table_name FROM information_schema.columns "
        "WHERE table_schema = current_schema() AND table_name LIKE %s "
        "AND column_name IN ('chiave_tipo', 'chiave') "
        "GROUP BY table_name HAVING count(DISTINCT column_name) = 2",
        (r"\_backup\_mig\_quaderno\_record\_%",))
    return sorted({r[0] for r in (cur.fetchall() or [])
                   if r and isinstance(r[0], str) and _RE_COPIA_QUADERNO.fullmatch(r[0])})


def cancella_dati_account(cur, user_id):
    """Cancella o anonimizza tutte le righe legate all'account `user_id`.

    `user_id` deve venire dal token (la rotta lo verifica prima). Restituisce
    {passo: righe toccate}. Non fa commit/rollback: lo fa il chiamante."""
    uid = str(int(user_id))   # sempre un intero: niente stringhe libere nelle query
    conti = {}

    tutte = (["utenti", "sessioni", "log_domande", "conversazioni", "esperimenti", "menu",
              "trial_chat", "trial_uso", "app_logs", "funnel_eventi", "ai_usage_log",
              "verifica_email", "reset_token", "sso_tokens", "stripe_events"]
             + list(TABELLE_COLLEGAMENTO) + list(TABELLE_LOCALE)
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
    # Vincoli verso utenti(id): solo quelli che questo modulo gestisce, altrimenti si annulla
    # tutto adesso, prima di toccare qualsiasi riga.
    estranei = sorted(_vincoli_verso_utenti(cur) - VINCOLI_GESTITI)
    if estranei:
        raise VincoloNonGestito("vincolo verso utenti non gestito da: " + ", ".join(estranei))
    # HACCP T1: lucchetto comune sui locali e invariante «almeno un titolare», prima di ogni modifica
    _blocca_locali_e_controlla(cur, uid, col)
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
    def per_chiave(passo, tabella_sql):
        if token:
            esegui(passo, f"DELETE FROM {tabella_sql} WHERE (chiave_tipo = 'user' AND chiave = %s) "
                          "OR (chiave_tipo = 'device' AND chiave = ANY(%s))", (uid, token))
        else:
            esegui(passo, f"DELETE FROM {tabella_sql} WHERE chiave_tipo = 'user' AND chiave = %s", (uid,))

    for t in TABELLE_CHIAVE_UTENTE:
        if ha(t, "chiave_tipo", "chiave"):
            per_chiave(t, t)
    for t in _copie_quaderno(cur):
        per_chiave(t, f'"{t}"')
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
    # stripe_events: l'evento resta (event_id serve a non attivare due volte lo stesso pagamento
    # se Stripe rimanda l'evento); l'id utente no. Gli obblighi contabili stanno su Stripe e nelle
    # fatture, non in questa tabella (revisore 19/12 notte).
    if ha("stripe_events", "user_id"):
        esegui("stripe_events (anonimizzate)",
               "UPDATE stripe_events SET user_id = NULL WHERE user_id::text = %s", (uid,))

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

    # 7) Collegamenti con Cifra (D0 M2): registro anonimizzato, il resto cancellato.
    if ha("collegamento", "id", "user_id"):
        cur.execute("SELECT id FROM collegamento WHERE user_id = %s ORDER BY id FOR UPDATE", (int(uid),))
        ids = [r[0] for r in (cur.fetchall() or [])]
        if ids and ha("collegamento_accessi", "collegamento_id", "impronta", "risorsa_id", "ip_hmac"):
            esegui("collegamento_accessi (anonimizzate)",
                   "UPDATE collegamento_accessi SET collegamento_id = NULL, impronta = NULL, "
                   "risorsa_id = NULL, ip_hmac = NULL WHERE collegamento_id = ANY(%s)", (ids,))
        if ha("collegamento_richiesta", "confermata_da", "collegamento_id"):
            esegui("collegamento_richiesta",
                   "DELETE FROM collegamento_richiesta WHERE confermata_da = %s OR collegamento_id = ANY(%s)",
                   (int(uid), ids))
        if ids and ha("collegamento_token", "collegamento_id"):
            esegui("collegamento_token", "DELETE FROM collegamento_token WHERE collegamento_id = ANY(%s)",
                   (ids,))
        if ids and ha("collegamento_limiti", "chiave"):
            esegui("collegamento_limiti", "DELETE FROM collegamento_limiti WHERE chiave LIKE ANY(%s)",
                   (["coll:%d:%%" % i for i in ids],))
        esegui("collegamento", "DELETE FROM collegamento WHERE user_id = %s", (int(uid),))
    if ha("collegamento_avviso_reset", "user_id"):
        esegui("collegamento_avviso_reset", "DELETE FROM collegamento_avviso_reset WHERE user_id = %s",
               (int(uid),))

    # 7-bis) HACCP T1: il locale resta (M8), l'account sparisce dalle sue righe.
    if ha("locale_membro", "user_id", "stato", "al", "chiuso_da"):
        esegui("locale_membro (attive, chiuse e anonimizzate)",
               "UPDATE locale_membro SET stato = 'account_cancellato', al = now(), user_id = NULL "
               "WHERE user_id = %s AND stato = 'attivo'", (int(uid),))
        esegui("locale_membro (storiche, anonimizzate)",
               "UPDATE locale_membro SET user_id = NULL WHERE user_id = %s", (int(uid),))
        esegui("locale_membro (chiuso_da, anonimizzate)",
               "UPDATE locale_membro SET chiuso_da = NULL WHERE chiuso_da = %s", (int(uid),))
    if ha("locale", "creato_da"):
        esegui("locale (creato_da, anonimizzate)", "UPDATE locale SET creato_da = NULL WHERE creato_da = %s",
               (int(uid),))
    if ha("locale", "chiuso_da"):
        esegui("locale (chiuso_da, anonimizzate)", "UPDATE locale SET chiuso_da = NULL WHERE chiuso_da = %s",
               (int(uid),))
    if ha("locale_invito", "creato_da", "usato_da", "email_hmac", "usato_il", "revocato_il", "scade_il"):
        # gli inviti aperti creati dall'account muoiono con lui (come alla rimozione)
        esegui("locale_invito (aperti creati dall'account, revocati)",
               "UPDATE locale_invito SET revocato_il = now(), email_hmac = NULL, email_mascherata = NULL "
               "WHERE creato_da = %s AND usato_il IS NULL AND revocato_il IS NULL", (int(uid),))
        esegui("locale_invito (creato_da, anonimizzate)",
               "UPDATE locale_invito SET creato_da = NULL WHERE creato_da = %s", (int(uid),))
        esegui("locale_invito (usato_da, anonimizzate)",
               "UPDATE locale_invito SET usato_da = NULL WHERE usato_da = %s", (int(uid),))
        hmac_email = []
        if email:
            try:
                from routes.persone_locale import email_hmac_tutte as _email_hmac_tutte, _ChiaveMancante
                try:
                    hmac_email = _email_hmac_tutte(email)
                except _ChiaveMancante:
                    # senza HACCP_LOCALE_CHIAVE non si riconoscono per email: restano fino alla
                    # scadenza (≤ 7 giorni) e poi li cancella pulisci_inviti_scaduti (qui sotto, a ogni
                    # scrittura delle rotte Persone o con `flask pulisci-inviti-locale`)
                    hmac_email = []
            except ImportError:
                hmac_email = []
        if hmac_email:
            esegui("locale_invito (aperti all'email dell'account, cancellati)",
                   "DELETE FROM locale_invito WHERE email_hmac = ANY(%s) AND usato_il IS NULL", (hmac_email,))
        from routes.persone_locale import pulisci_inviti_scaduti
        conti["locale_invito (scaduti, cancellati)"] = max(pulisci_inviti_scaduti(cur) or 0, 0)
    if ha("locale_limiti", "chiave"):
        esegui("locale_limiti", "DELETE FROM locale_limiti WHERE chiave = ANY(%s)",
               (["azione:" + uid, "crea:" + uid, "accetta:" + uid,
                 # revisione interna #879 (P2-6): contatore giornaliero dell'Analisi foto (routes/api.py)
                 "foto:" + uid],))

    # 8) Sessioni (dopo aver usato i token) e infine l'account.
    if ha("sessioni", "user_id"):
        esegui("sessioni", "DELETE FROM sessioni WHERE user_id = %s", (int(uid),))
    # utenti: la riga si CANCELLA (revisore 19/12 notte). Prima restava come segnaposto anonimo
    # (email finta, password 'DELETED'): nessun vincolo tecnico lo impone (l'unica chiave esterna
    # nota, sessioni.user_id, è già vuota) e l'id SERIAL non viene mai riusato.
    esegui("utenti (cancellata)", "DELETE FROM utenti WHERE id = %s", (int(uid),))
    return conti
