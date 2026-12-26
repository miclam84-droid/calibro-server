# ============================================================
# oss.py — osservabilità: tabella app_logs, scrittura log difensiva,
# e metriche per /admin/context (Galileo Control Panel).
# Usa gli helper di db.py (_get_conn/_release_conn). Il logging non deve
# MAI rompere l'app: ogni funzione è avvolta in try/except e fallisce in
# silenzio se il DB non è disponibile.
# ============================================================
import os
from datetime import datetime, timezone

from db import _get_conn, _release_conn

_TABLE_PRONTA = False  # flag: crea la tabella una sola volta per processo


def _iso(ts):
    """TIMESTAMPTZ -> stringa ISO8601 con Z. Robusto se ts è None o già stringa."""
    if ts is None:
        return None
    if isinstance(ts, str):
        return ts
    try:
        return ts.astimezone(timezone.utc).replace(tzinfo=None).isoformat() + "Z"
    except Exception:
        try:
            return ts.isoformat()
        except Exception:
            return str(ts)


def _ensure(conn):
    """Crea app_logs + indici se non esistono, e purga i log oltre 30 giorni.
    Idempotente. Gira una sola volta per processo grazie al flag."""
    global _TABLE_PRONTA
    if _TABLE_PRONTA:
        return
    cur = conn.cursor()
    cur.execute("""
        CREATE TABLE IF NOT EXISTS app_logs (
            id           SERIAL PRIMARY KEY,
            ts           TIMESTAMPTZ DEFAULT NOW(),
            level        VARCHAR(10),
            endpoint     VARCHAR(200),
            user_id      INTEGER,
            message      TEXT,
            stack_trace  TEXT,
            duration_ms  INTEGER
        )
    """)
    cur.execute("CREATE INDEX IF NOT EXISTS idx_logs_ts    ON app_logs(ts DESC)")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_logs_level ON app_logs(level, ts DESC)")
    cur.execute("DELETE FROM app_logs WHERE ts < NOW() - INTERVAL '30 days'")
    conn.commit()
    cur.close()
    _TABLE_PRONTA = True


def funnel_write(evento, user_id=None, email=None, utm_campaign=None, utm_content=None):
    """Scrive un evento nel funnel di conversione (tabella funnel_eventi).
    Eventi validi (come li legge oss.metriche): 'signup', 'activation', 'paywall_hit', 'paid'.
    Difensiva come log_write: non solleva mai eccezioni. Se manca sia user_id sia email,
    l'evento non viene contato dal funnel (che conta utenti unici) — ma lo scriviamo comunque
    per non perdere il segnale. GDPR: solo id/email + UTM, nessun testo libero o dato sensibile."""
    conn = None
    try:
        conn = _get_conn()
        if conn is None:
            return
        cur = conn.cursor()
        # prima istruzione: account cancellato → evento senza id né email (revisore 19/12 sera)
        if user_id is not None:
            from auth import id_per_registro
            if id_per_registro(cur, user_id) is None:
                user_id, email = None, None
        cur.execute("""
            CREATE TABLE IF NOT EXISTS funnel_eventi (
                id SERIAL PRIMARY KEY,
                evento TEXT NOT NULL,
                user_id INTEGER,
                email TEXT,
                utm_campaign TEXT,
                utm_content TEXT,
                ts TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        cur.execute("CREATE INDEX IF NOT EXISTS idx_funnel_evt ON funnel_eventi(evento, ts DESC)")
        cur.execute(
            "INSERT INTO funnel_eventi (evento, user_id, email, utm_campaign, utm_content) "
            "VALUES (%s, %s, %s, %s, %s)",
            (str(evento)[:40], user_id, (email or None), (utm_campaign or None), (utm_content or None)),
        )
        conn.commit()
        cur.close()
    except Exception:
        pass
    finally:
        if conn is not None:
            _release_conn(conn)


def log_write(level, endpoint, user_id, message, stack, duration_ms):
    """Scrive una riga in app_logs. Non solleva mai eccezioni:
    se il DB non risponde, il log si perde ma la richiesta continua."""
    conn = None
    try:
        conn = _get_conn()
        if conn is None:
            return
        _ensure(conn)
        cur = conn.cursor()
        # prima istruzione: niente id di un account cancellato (revisore 19/12 sera)
        from auth import id_per_registro
        user_id = id_per_registro(cur, user_id)
        # PR errori-generici: messaggio e traceback ripuliti da email, token, chiavi e valori
        # dei DETAIL di Postgres prima di finire in app_logs
        try:
            from errori_interni import ripulisci as _rip
            message = _rip(message, 4000) if message is not None else None
            stack = _rip(stack, 8000) if stack is not None else None
        except Exception:
            pass
        cur.execute(
            "INSERT INTO app_logs (level, endpoint, user_id, message, stack_trace, duration_ms) "
            "VALUES (%s, %s, %s, %s, %s, %s)",
            (level, (endpoint or "")[:200], user_id, message, stack, duration_ms),
        )
        conn.commit()
        cur.close()
    except Exception:
        pass
    finally:
        if conn is not None:
            _release_conn(conn)


def _scalar(cur, sql):
    """Esegue una query che ritorna un singolo numero; 0 in caso di errore."""
    try:
        cur.execute(sql)
        r = cur.fetchone()
        return int(r[0]) if r and r[0] is not None else 0
    except Exception:
        return 0


def metriche():
    """Costruisce il dict del contratto /admin/context concordato con Cifra.
    Difensiva: se una query fallisce, quel campo torna a 0 / [] senza far
    fallire l'intero endpoint."""
    out = {
        "app": "matter",
        "timestamp": datetime.now(timezone.utc).replace(tzinfo=None).isoformat() + "Z",
        "utenti_totali": 0,
        "utenti_attivi_7gg": 0,
        "nuovi_7gg": 0,
        "errori_24h": 0,
        "ultimi_errori": [],
        "endpoint_lenti": [],
        "piano_pro": 0,
        "piano_free": 0,
        "prezzo_pro_eur": 19.99,
        "mrr_eur": 0.0,
        "arpu_eur": 0.0,
        "costi_ai": {"oggi_usd": 0.0, "sett_usd": 0.0, "mese_usd": 0.0, "per_modello_30gg": []},
        "margine_mese_eur_stimato": 0.0,
        # Contratto col Galileo Control Panel (schema Cifra): spesa AI in EUR, STIMATA.
        "ai_costs": {
            "stima": True, "valuta": "EUR",
            "cost_eur_24h": 0.0, "tokens_24h": 0, "chiamate_24h": 0,
            "cost_eur_mese": 0.0, "chiamate_mese": 0, "proiezione_mese_eur": 0.0,
            "per_modello_mese": [],
        },
    }
    conn = None
    try:
        conn = _get_conn()
        if conn is None:
            return out
        _ensure(conn)
        cur = conn.cursor()

        tot = _scalar(cur, "SELECT COUNT(*) FROM utenti")
        pro = _scalar(cur, "SELECT COUNT(*) FROM utenti WHERE piano = 'pro'")
        out["utenti_totali"] = tot
        out["piano_pro"] = pro
        out["piano_free"] = max(tot - pro, 0)
        # ricavi per il Galileo Control Panel: MRR = paganti × prezzo Pro mensile.
        # Prezzo da env (aggiornabile senza deploy); default 19,99€.
        try:
            _prezzo = float(os.environ.get("PREZZO_PRO_MESE", "19.99"))
        except Exception:
            _prezzo = 19.99
        out["prezzo_pro_eur"] = round(_prezzo, 2)
        out["mrr_eur"] = round(pro * _prezzo, 2)
        out["arpu_eur"] = round((pro * _prezzo) / tot, 2) if tot else 0.0
        out["nuovi_7gg"] = _scalar(
            cur, "SELECT COUNT(*) FROM utenti WHERE ts > NOW() - INTERVAL '7 days'")
        out["utenti_attivi_7gg"] = _scalar(
            cur, "SELECT COUNT(DISTINCT user_id) FROM sessioni "
                 "WHERE ts > NOW() - INTERVAL '7 days'")
        out["errori_24h"] = _scalar(
            cur, "SELECT COUNT(*) FROM app_logs "
                 "WHERE level = 'ERROR' AND ts > NOW() - INTERVAL '24 hours'")

        # ultimi 10 errori
        try:
            cur.execute(
                "SELECT endpoint, message, ts FROM app_logs "
                "WHERE level = 'ERROR' ORDER BY ts DESC LIMIT 10")
            out["ultimi_errori"] = [
                {"endpoint": r[0], "message": r[1], "ts": _iso(r[2])}
                for r in cur.fetchall()
            ]
        except Exception:
            pass

        # endpoint lenti (media ms, ultime 24h)
        try:
            cur.execute(
                "SELECT endpoint, AVG(duration_ms)::int AS avg_ms FROM app_logs "
                "WHERE level = 'WARN' AND ts > NOW() - INTERVAL '24 hours' "
                "GROUP BY endpoint ORDER BY avg_ms DESC LIMIT 10")
            out["endpoint_lenti"] = [
                {"endpoint": r[0], "avg_ms": int(r[1]) if r[1] is not None else 0}
                for r in cur.fetchall()
            ]
        except Exception:
            pass

        # ── FUNNEL di conversione (tabella funnel_eventi, ultimi 30gg) ──
        # Esposto al Galileo Control Panel: eventi, conversioni tra stadi,
        # e attribuzione content->paid. Difensivo: se la tabella non esiste
        # ancora (nessun evento), tutto torna a 0/[] senza far fallire il resto.
        funnel = {
            "signup_30gg": 0, "activation_30gg": 0, "paywall_30gg": 0, "paid_30gg": 0,
            "conv_signup_activation_pct": None,
            "conv_activation_paywall_pct": None,
            "conv_paywall_paid_pct": None,
            "conv_signup_paid_pct": None,
            "content_to_paid": [],
        }
        try:
            cur.execute("SELECT to_regclass('funnel_eventi')")
            if cur.fetchone()[0]:
                # utenti unici per stadio negli ultimi 30 giorni
                def _stage(evt):
                    return _scalar(cur,
                        "SELECT COUNT(DISTINCT COALESCE(user_id, email)) FROM funnel_eventi "
                        "WHERE evento = '%s' AND ts > NOW() - INTERVAL '30 days' "
                        "AND (user_id IS NOT NULL OR email IS NOT NULL)" % evt)
                s = _stage("signup"); a = _stage("activation")
                p = _stage("paywall_hit"); pd = _stage("paid")
                funnel["signup_30gg"] = s
                funnel["activation_30gg"] = a
                funnel["paywall_30gg"] = p
                funnel["paid_30gg"] = pd
                def _pct(x, y): return round(100.0 * x / y, 1) if y else None
                funnel["conv_signup_activation_pct"] = _pct(a, s)
                funnel["conv_activation_paywall_pct"] = _pct(p, a)
                funnel["conv_paywall_paid_pct"] = _pct(pd, p)
                funnel["conv_signup_paid_pct"] = _pct(pd, s)
                # content -> paid: paganti per campagna/contenuto UTM
                try:
                    cur.execute(
                        "SELECT COALESCE(utm_campaign,'(nessuna)'), "
                        "COALESCE(utm_content,'(nessuno)'), COUNT(*) "
                        "FROM funnel_eventi WHERE evento='paid' "
                        "AND ts > NOW() - INTERVAL '30 days' "
                        "GROUP BY utm_campaign, utm_content ORDER BY COUNT(*) DESC LIMIT 10")
                    funnel["content_to_paid"] = [
                        {"campagna": r[0], "contenuto": r[1], "paganti": int(r[2])}
                        for r in cur.fetchall()
                    ]
                except Exception:
                    pass
        except Exception:
            pass
        out["funnel"] = funnel

        # COSTI AI (tabella ai_usage_log del gateway) per il pannello unico: serve il MARGINE, non solo i ricavi
        costi = {"oggi_usd": 0.0, "sett_usd": 0.0, "mese_usd": 0.0, "per_modello_30gg": []}
        try:
            cur.execute("SELECT to_regclass('ai_usage_log')")
            if cur.fetchone()[0]:
                def _costo(sql):
                    try:
                        cur.execute(sql); r = cur.fetchone()
                        return round(float(r[0]), 4) if r and r[0] is not None else 0.0
                    except Exception:
                        return 0.0
                costi["oggi_usd"] = _costo("SELECT COALESCE(SUM(cost_usd),0) FROM ai_usage_log WHERE ts::date = CURRENT_DATE")
                costi["sett_usd"] = _costo("SELECT COALESCE(SUM(cost_usd),0) FROM ai_usage_log WHERE ts > NOW() - INTERVAL '7 days'")
                costi["mese_usd"] = _costo("SELECT COALESCE(SUM(cost_usd),0) FROM ai_usage_log WHERE ts > NOW() - INTERVAL '30 days'")
                try:
                    cur.execute("SELECT model, COUNT(*), COALESCE(SUM(cost_usd),0) FROM ai_usage_log "
                                "WHERE ts > NOW() - INTERVAL '30 days' GROUP BY model ORDER BY SUM(cost_usd) DESC LIMIT 10")
                    costi["per_modello_30gg"] = [{"modello": r[0], "chiamate": int(r[1]),
                                                  "costo_usd": round(float(r[2]), 4)} for r in cur.fetchall()]
                except Exception:
                    pass
                # AI_COSTS (schema Cifra, EUR) per il pannello unico. Stesso dato di ai_usage_log,
                # convertito USD->EUR (~0.92, stima). Mese = CALENDARIO (date_trunc), 24h = ultime 24h.
                try:
                    import calendar as _cal, datetime as _dt
                    _R = 0.92
                    cur.execute("SELECT COALESCE(SUM(cost_usd),0), COALESCE(SUM(tokens_in+tokens_out),0), "
                                "COUNT(*) FROM ai_usage_log WHERE ts > NOW() - INTERVAL '24 hours'")
                    _r24 = cur.fetchone()
                    cur.execute("SELECT COALESCE(SUM(cost_usd),0), COUNT(*) FROM ai_usage_log "
                                "WHERE ts >= date_trunc('month', NOW())")
                    _rm = cur.fetchone()
                    _cost_mese = round(float(_rm[0]) * _R, 2)
                    _oggi = _dt.date.today()
                    _gtot = _cal.monthrange(_oggi.year, _oggi.month)[1]
                    _proj = round(_cost_mese / _oggi.day * _gtot, 2) if _oggi.day else _cost_mese
                    cur.execute("SELECT model, COALESCE(SUM(cost_usd),0), COUNT(*) FROM ai_usage_log "
                                "WHERE ts >= date_trunc('month', NOW()) GROUP BY model "
                                "ORDER BY SUM(cost_usd) DESC LIMIT 10")
                    _perm = [{"modello": r[0], "cost_eur": round(float(r[1]) * _R, 2), "chiamate": int(r[2])}
                             for r in cur.fetchall()]
                    out["ai_costs"] = {
                        "stima": True, "valuta": "EUR",
                        "cost_eur_24h": round(float(_r24[0]) * _R, 2),
                        "tokens_24h": int(_r24[1]), "chiamate_24h": int(_r24[2]),
                        "cost_eur_mese": _cost_mese, "chiamate_mese": int(_rm[1]),
                        "proiezione_mese_eur": _proj, "per_modello_mese": _perm,
                    }
                except Exception:
                    pass
        except Exception:
            pass
        out["costi_ai"] = costi
        out["margine_mese_eur_stimato"] = round(out.get("mrr_eur", 0.0) - costi["mese_usd"], 2)

        cur.close()
    except Exception:
        pass
    finally:
        if conn is not None:
            _release_conn(conn)
    return out


def logs_recenti(level=None, ore=24, limite=100):
    """Righe di log recenti per /admin/logs (consultazione interna)."""
    conn = None
    righe = []
    try:
        conn = _get_conn()
        if conn is None:
            return righe
        _ensure(conn)
        cur = conn.cursor()
        sql = ("SELECT ts, level, endpoint, user_id, message, duration_ms FROM app_logs "
               "WHERE ts > NOW() - INTERVAL %s")
        params = [f"{int(ore)} hours"]
        if level:
            sql += " AND level = %s"
            params.append(level)
        sql += " ORDER BY ts DESC LIMIT %s"
        params.append(int(limite))
        cur.execute(sql, params)
        righe = [
            {"ts": _iso(r[0]), "level": r[1], "endpoint": r[2],
             "user_id": r[3], "message": r[4], "duration_ms": r[5]}
            for r in cur.fetchall()
        ]
        cur.close()
    except Exception:
        pass
    finally:
        if conn is not None:
            _release_conn(conn)
    return righe


def logs_summary(giorni=7):
    """Conteggio errori per endpoint negli ultimi N giorni, per /admin/logs/summary."""
    conn = None
    out = []
    try:
        conn = _get_conn()
        if conn is None:
            return out
        _ensure(conn)
        cur = conn.cursor()
        cur.execute(
            "SELECT endpoint, level, COUNT(*) AS n FROM app_logs "
            "WHERE ts > NOW() - INTERVAL %s "
            "GROUP BY endpoint, level ORDER BY n DESC LIMIT 50",
            [f"{int(giorni)} days"])
        out = [{"endpoint": r[0], "level": r[1], "count": int(r[2])}
               for r in cur.fetchall()]
        cur.close()
    except Exception:
        pass
    finally:
        if conn is not None:
            _release_conn(conn)
    return out
