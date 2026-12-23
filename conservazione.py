# ============================================================
# conservazione.py — regola dei 90 giorni sui dati veri (spec 22/12/2026,
# docs/sprint6/legale/SPEC-CONSERVAZIONE-90-GIORNI-22-12.md, fuori dal repo).
#
# STATO: bozza. La spec NON è ancora approvata dal revisore. Il modo predefinito
# è «spento»: la rotta /cron/conservazione conta e basta, come il dry-run
# (sql/CONSERVAZIONE_90_DRYRUN_sola_lettura.sql). Il merge non cancella niente.
#
# Regole (spec §4.2):
#  - elenco CHIUSO dei passi (PASSI, qui sotto): nessun nome di tabella, colonna o
#    condizione arriva dalla richiesta;
#  - limite: mezzanotte (ora di Roma) di 90 giorni fa, calcolato da Postgres UNA volta
#    per giro con la stessa espressione del dry-run (app_logs: 30 giorni);
#  - modo «spento»: ogni transazione è READ ONLY (lo impone Postgres) e finisce con
#    rollback: nessuna scrittura possibile, nemmeno per errore;
#  - a lotti (500 righe scelte per chiave primaria, o per ctid dove la chiave è doppia),
#    commit dopo ogni lotto; un passo non tocca MAI più righe di quelle contate prima di
#    partire (né più del tetto, né più degli attesi);
#  - tetto per passo e per chiamata (CONSERVAZIONE_MAX_RIGHE, 5.000): un passo che non ci
#    sta non parte (stato «sopra_tetto»);
#  - tempo massimo per chiamata (60 s): oltre, il passo resta «incompleto» e i passi
#    dopo non partono; riprende alla chiamata dopo;
#  - nessun DDL: tabella o colonna mancante → passo «manca»;
#  - nei conteggi e nei log solo numeri e testi fissi; di un errore solo il tipo.
# ============================================================
import datetime
import re
import time
from collections import namedtuple

from cancellazione_account import _colonne_presenti, _vincoli_verso_utenti, VINCOLI_GESTITI

MODI = ("spento", "con_attesi", "automatico")
TETTO_PREDEFINITO = 5000
LOTTO = 500
TEMPO_MAX_S = 60.0
# Numero fisso del lucchetto di Postgres (pg_try_advisory_lock): un solo giro alla volta,
# anche con più worker. Nessun altro punto del codice usa lucchetti consultivi.
LUCCHETTO = 90_2212_2026
# Ogni istruzione si ferma da sola dopo 25 secondi (SET LOCAL: vale solo nella transazione).
TIMEOUT_ISTRUZIONE_MS = 25000

# gruppo: le righe del gruppo (per righe_totali, come il dry-run)
# condizione: in più al gruppo, le righe da toccare oggi
# chiave: colonna usata per scegliere i lotti ("ctid" per le tabelle a chiave doppia)
# colonne: devono esistere tutte, altrimenti il passo è «manca»
Passo = namedtuple("Passo", "n nome tabella azione colonne chiave gruppo condizione svuota")

_RE_DATA = r"'^\d{4}-\d{2}-\d{2}$'"

PASSI = (
    Passo(1, "log_domande — tipo supporto", "log_domande", "CANCELLA",
          ("id", "ts", "tipo"), "id",
          "tipo = 'supporto'", "ts < %(lim)s", None),
    Passo(2, "log_domande — chat (risposta, fallback, altri tipi con testo)", "log_domande", "ANONIMIZZA",
          ("id", "ts", "tipo", "domanda", "feedback_nota", "user_id"), "id",
          "(tipo IS NULL OR tipo NOT IN ('supporto', 'nodo', 'calcolo'))",
          "ts < %(lim)s AND (domanda IS NOT NULL OR feedback_nota IS NOT NULL OR user_id IS NOT NULL)",
          "domanda = NULL, feedback_nota = NULL, user_id = NULL"),
    Passo(3, "log_domande — nodo e calcolo (la domanda resta)", "log_domande", "ANONIMIZZA",
          ("id", "ts", "tipo", "feedback_nota", "user_id"), "id",
          "tipo IN ('nodo', 'calcolo')",
          "ts < %(lim)s AND (feedback_nota IS NOT NULL OR user_id IS NOT NULL)",
          "feedback_nota = NULL, user_id = NULL"),
    Passo(4, "funnel_eventi", "funnel_eventi", "ANONIMIZZA",
          ("id", "ts", "email", "user_id", "meta"), "id",
          "TRUE", "ts < %(lim)s AND (email IS NOT NULL OR user_id IS NOT NULL OR meta IS NOT NULL)",
          "email = NULL, user_id = NULL, meta = NULL"),
    Passo(5, "trial_chat", "trial_chat", "CANCELLA", ("id", "ts"), "id",
          "TRUE", "ts < %(lim)s", None),
    Passo(6, "trial_uso", "trial_uso", "CANCELLA", ("id", "ts"), "id",
          "TRUE", "ts < %(lim)s", None),
    Passo(7, "gen_cap", "gen_cap", "CANCELLA", ("giorno",), "ctid",
          "TRUE", "giorno < %(lim_g)s::date", None),
    Passo(8, "assistente_uso (giorno AAAA-MM-GG)", "assistente_uso", "CANCELLA", ("giorno",), "ctid",
          "TRUE", "giorno ~ " + _RE_DATA + " AND giorno < %(lim_g_txt)s", None),
    Passo(9, "assistente_uso — giorno in formato strano (NON toccate)", "assistente_uso", "INFO",
          ("giorno",), None,
          "giorno IS NULL OR giorno !~ " + _RE_DATA, None, None),
    Passo(10, "quota_account", "quota_account", "CANCELLA", ("giorno",), "ctid",
          "TRUE", "giorno < %(lim_g)s::date", None),
    Passo(11, "quota_turni", "quota_turni", "CANCELLA", ("turn_id", "giorno"), "turn_id",
          "TRUE", "giorno < %(lim_g)s::date", None),
    Passo(12, "app_logs (30 giorni)", "app_logs", "CANCELLA", ("id", "ts"), "id",
          "TRUE", "ts < %(lim30)s", None),
    Passo(13, "sessioni scadute da più di 90 giorni", "sessioni", "CANCELLA", ("token", "scade", "ts"), "token",
          "TRUE", "scade < %(lim)s", None),
    Passo(14, "verifica_email", "verifica_email", "CANCELLA", ("token", "ts"), "token",
          "TRUE", "ts < %(lim)s", None),
    Passo(15, "reset_token", "reset_token", "CANCELLA", ("token", "ts"), "token",
          "TRUE", "ts < %(lim)s", None),
    Passo(16, "sso_tokens", "sso_tokens", "CANCELLA", ("token", "created_at"), "token",
          "TRUE", "created_at < %(lim_utc)s::timestamp", None),
    # gruppo completato a runtime con «AND bloccato_il IS NULL» se la colonna c'è (script B1)
    Passo(17, "utenti mai verificati (non bloccati, non segnaposto DELETED, senza sessioni)", "utenti", "CANCELLA",
          ("id", "ts", "attivo", "password_h"), "id",
          "attivo = FALSE AND password_h <> 'DELETED'",
          "ts < %(lim)s AND NOT EXISTS (SELECT 1 FROM sessioni s WHERE s.user_id = utenti.id "
          "AND s.scade >= %(lim)s)", None),
    Passo(18, "jobs_ricette (rete di sicurezza)", "jobs_ricette", "CANCELLA", ("job_id", "creato_il"), "job_id",
          "TRUE", "creato_il < %(lim_utc)s::timestamp", None),
    Passo(19, "file_temporanei (rete di sicurezza)", "file_temporanei", "CANCELLA", ("id", "creato_il"), "id",
          "TRUE", "creato_il < %(lim)s", None),
)

# Le uniche tabelle che questo modulo nomina (un test lo verifica su ogni istruzione).
TABELLE = tuple(sorted({p.tabella for p in PASSI}))

# Stessa espressione del dry-run: mezzanotte di Roma di 90 giorni fa, fissa per tutta la giornata.
_SQL_LIMITI = (
    "SELECT l, l + interval '60 days', (l AT TIME ZONE 'UTC'), (l AT TIME ZONE 'Europe/Rome')::date "
    "FROM (SELECT (date_trunc('day', now() AT TIME ZONE 'Europe/Rome') - interval '90 days') "
    "AT TIME ZONE 'Europe/Rome' AS l) x")

_RE_ATTESI = re.compile(r"(\d{1,2})\s*:\s*(\d+|MANCA)")


def leggi_modo(valore):
    """(modo, sconosciuto). Assente, vuoto o sconosciuto → «spento» (conta e basta)."""
    v = (valore or "").strip().lower()
    if not v:
        return "spento", False
    if v in MODI:
        return v, False
    return "spento", True


def leggi_tetto(valore):
    """CONSERVAZIONE_MAX_RIGHE: intero positivo; altrimenti 5.000."""
    try:
        n = int(str(valore).strip())
        return n if n > 0 else TETTO_PREDEFINITO
    except (TypeError, ValueError):
        return TETTO_PREDEFINITO


def leggi_attesi(testo):
    """La riga 99 del dry-run («1:0 2:660 ... 19:0») → {n: righe attese o None se MANCA}.
    None se il testo manca, non contiene coppie valide o dà due valori diversi allo stesso passo."""
    if not isinstance(testo, str) or not testo.strip():
        return None
    attesi = {}
    for n, v in _RE_ATTESI.findall(testo):
        n = int(n)
        v = None if v == "MANCA" else int(v)
        if n in attesi and attesi[n] != v:
            return None
        attesi[n] = v
    return attesi or None


def _conta(cur, sql, params):
    cur.execute(sql, params)
    r = cur.fetchone()
    return int(r[0]) if r and r[0] is not None else 0


def _sql_lotto(p, gruppo):
    dove = f"({gruppo}) AND ({p.condizione})"
    if p.chiave == "ctid":
        scelta = f"ctid = ANY(ARRAY(SELECT ctid FROM {p.tabella} WHERE {dove} LIMIT %(n)s))"
    else:
        scelta = f"{p.chiave} IN (SELECT {p.chiave} FROM {p.tabella} WHERE {dove} ORDER BY {p.chiave} LIMIT %(n)s)"
    if p.azione == "ANONIMIZZA":
        return f"UPDATE {p.tabella} SET {p.svuota} WHERE {scelta}"
    return f"DELETE FROM {p.tabella} WHERE {scelta}"


def riga_attesi(passi):
    """Stesso formato della riga 99 del dry-run (passi 1-19)."""
    out = []
    for r in passi:
        v = r.get("da_toccare_prima")
        out.append(f"{r['n']}:{'MANCA' if r['stato'] == 'manca' or v is None else v}")
    return " ".join(out)


def esegui_giro(conn, modo="spento", attesi=None, tetto=TETTO_PREDEFINITO, lotto=LOTTO,
                tempo_max=TEMPO_MAX_S, orologio=time.monotonic):
    """Un giro di conservazione sulla connessione `conn` (presa e restituita dal chiamante).

    Restituisce un dizionario di soli numeri e testi fissi:
    {"esito": "fatto" | "gia_in_corso", "modo", "limite", "limite_30", "passi": [...], ...}.
    Il lucchetto si prende e si rilascia qui (anche in caso di errore)."""
    if modo not in MODI:
        modo = "spento"
    sola_lettura = modo == "spento"
    t0 = orologio()
    cur = conn.cursor()

    def inizio():
        # Prima istruzione di ogni transazione. In modo spento Postgres rifiuta ogni scrittura.
        if sola_lettura:
            cur.execute("SET TRANSACTION READ ONLY")
        cur.execute(f"SET LOCAL statement_timeout = {int(TIMEOUT_ISTRUZIONE_MS)}")

    def fine():
        if sola_lettura:
            conn.rollback()
        else:
            conn.commit()

    inizio()
    cur.execute("SELECT pg_try_advisory_lock(%s)", (LUCCHETTO,))
    r = cur.fetchone()
    preso = bool(r and r[0])
    fine()
    if not preso:
        return {"esito": "gia_in_corso", "modo": modo, "passi": []}

    try:
        return _giro(conn, cur, modo, attesi, tetto, lotto, tempo_max, orologio, t0, inizio, fine)
    finally:
        try:
            conn.rollback()
            inizio()
            cur.execute("SELECT pg_advisory_unlock(%s)", (LUCCHETTO,))
            conn.rollback()
        except Exception:
            # connessione rotta: il lucchetto muore con la sessione; la si chiude per sicurezza
            try:
                conn.close()
            except Exception:
                pass


def _giro(conn, cur, modo, attesi, tetto, lotto, tempo_max, orologio, t0, inizio, fine):
    sola_lettura = modo == "spento"
    inizio()
    cur.execute(_SQL_LIMITI)
    lim, lim30, lim_utc, lim_g = cur.fetchone()
    col = _colonne_presenti(cur, TABELLE)
    fine()
    params = {"lim": lim, "lim30": lim30, "lim_utc": lim_utc, "lim_g": lim_g,
              "lim_g_txt": lim_g.strftime("%Y-%m-%d") if hasattr(lim_g, "strftime") else str(lim_g)}
    ha_bloccato = "bloccato_il" in col.get("utenti", set())

    report = {"esito": "fatto", "modo": modo,
              "limite": params["lim_g_txt"],
              "limite_30": ((lim_g + datetime.timedelta(days=60)).strftime("%Y-%m-%d")
                            if isinstance(lim_g, datetime.date) else None),
              "tetto": tetto, "lotto": lotto, "bloccato_il_presente": ha_bloccato, "passi": []}
    budget = tetto
    tempo_finito = False
    stati = {}

    for p in PASSI:
        r = {"n": p.n, "tabella": p.tabella, "azione": p.azione, "stato": None,
             "righe_totali_prima": None, "da_toccare_prima": None, "toccate": 0, "lotti": 0,
             "da_toccare_dopo": None, "righe_totali_dopo": None}
        report["passi"].append(r)
        presenti = col.get(p.tabella, set())
        richieste = set(p.colonne)
        if p.n == 17:
            # il passo 17 legge anche sessioni (utenti con una sessione ancora valida restano)
            if not {"user_id", "scade"} <= col.get("sessioni", set()):
                richieste.add("__sessioni_mancanti__")
        if not richieste <= presenti:
            r["stato"] = "manca"
            stati[p.n] = "manca"
            continue
        if tempo_finito or orologio() - t0 > tempo_max:
            # tempo della chiamata finito: questo passo e i successivi non partono (né conteggi
            # né scritture); riprendono alla chiamata dopo
            tempo_finito = True
            r["stato"] = "incompleto"
            stati[p.n] = "incompleto"
            continue
        gruppo = p.gruppo
        if p.n == 17 and ha_bloccato:
            gruppo = f"({gruppo}) AND bloccato_il IS NULL"
        try:
            inizio()
            r["righe_totali_prima"] = _conta(cur, f"SELECT count(*) FROM {p.tabella} WHERE {gruppo}", params)
            if p.azione == "INFO":
                r["da_toccare_prima"] = 0
                fine()
                r["stato"] = "ok"
                stati[p.n] = "ok"
                continue
            da_toccare = _conta(cur, f"SELECT count(*) FROM {p.tabella} WHERE ({gruppo}) AND ({p.condizione})",
                                params)
            r["da_toccare_prima"] = da_toccare
            vincoli_estranei = []
            if p.n == 17 and not sola_lettura:
                vincoli_estranei = sorted(_vincoli_verso_utenti(cur) - VINCOLI_GESTITI)
            fine()
        except Exception as e:
            _annulla(conn)
            r["stato"] = "errore"
            r["errore"] = type(e).__name__
            stati[p.n] = "errore"
            continue

        if sola_lettura:
            r["stato"] = "ok"
            stati[p.n] = "ok"
            continue

        # ── da qui solo nei modi «con_attesi» e «automatico» ──
        if p.n == 17 and stati.get(13) != "ok":
            # sessioni non finite: cancellare utenti adesso urterebbe il vincolo sessioni.user_id
            r["stato"] = "saltato"
            r["motivo"] = "passo_13_non_ok"
            stati[p.n] = "saltato"
            continue
        if p.n == 17 and vincoli_estranei:
            r["stato"] = "saltato"
            r["motivo"] = "vincoli_verso_utenti"
            r["vincoli_sconosciuti"] = len(vincoli_estranei)
            stati[p.n] = "saltato"
            continue
        if modo == "con_attesi":
            atteso = (attesi or {}).get(p.n)
            if atteso is None or da_toccare > atteso:
                r["stato"] = "saltato_attesi"
                r["attesi"] = atteso
                stati[p.n] = "saltato_attesi"
                continue
        if da_toccare > tetto:
            r["stato"] = "sopra_tetto"
            r["motivo"] = "passo"
            stati[p.n] = "sopra_tetto"
            continue
        if da_toccare > budget:
            r["stato"] = "sopra_tetto"
            r["motivo"] = "chiamata"
            stati[p.n] = "sopra_tetto"
            continue

        # mai più righe di quelle contate prima di partire (già ≤ tetto, ≤ budget, ≤ attesi)
        massimo = da_toccare
        sql = _sql_lotto(p, gruppo)
        try:
            while r["toccate"] < massimo:
                if orologio() - t0 > tempo_max:
                    tempo_finito = True
                    break
                inizio()
                cur.execute(sql, dict(params, n=min(lotto, massimo - r["toccate"])))
                fatte = max(cur.rowcount or 0, 0)
                fine()
                r["lotti"] += 1
                r["toccate"] += fatte
                budget -= fatte
                if fatte == 0:
                    break
        except Exception as e:
            _annulla(conn)
            r["stato"] = "errore"
            r["errore"] = type(e).__name__
            stati[p.n] = "errore"
            continue
        try:
            inizio()
            r["righe_totali_dopo"] = _conta(cur, f"SELECT count(*) FROM {p.tabella} WHERE {gruppo}", params)
            r["da_toccare_dopo"] = _conta(
                cur, f"SELECT count(*) FROM {p.tabella} WHERE ({gruppo}) AND ({p.condizione})", params)
            fine()
        except Exception as e:
            _annulla(conn)
            r["errore_conteggio_dopo"] = type(e).__name__
        r["stato"] = "incompleto" if tempo_finito and r["toccate"] < massimo else "ok"
        stati[p.n] = r["stato"]

    report["riga_attesi"] = riga_attesi(report["passi"])
    report["toccate_totali"] = sum(r["toccate"] for r in report["passi"])
    report["durata_ms"] = int((orologio() - t0) * 1000)
    return report


def _annulla(conn):
    try:
        conn.rollback()
    except Exception:
        pass


def da_segnalare(report):
    """True se la chiamata deve rispondere 500 (cron-job.org avvisa Michele per email):
    un passo in errore, sopra il tetto, o il passo 17 saltato per un vincolo sconosciuto."""
    for r in report.get("passi", []):
        if r.get("stato") in ("errore", "sopra_tetto"):
            return True
        if r.get("stato") == "saltato" and r.get("motivo") == "vincoli_verso_utenti":
            return True
    return False
