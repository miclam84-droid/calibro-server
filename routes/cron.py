"""
Endpoint CRON — task schedulati chiamati da cron-job.org (Railway Hobby non ha cron nativo).
Protetti da ADMIN_SECRET: solo chi ha il segreto (il cron configurato da Michele) li chiama.
- /cron/ricarica-free   : ogni lunedì, +1 domanda gratis a chi ha esaurito (il "gancio")
- /cron/diario-settimanale : ogni domenica, email riepilogo "questa settimana hai misurato X"
- /cron/conservazione   : regola dei 90 giorni (conservazione.py). SOLO POST, segreto SOLO
                          nell'intestazione X-Admin-Secret (mai ?s=): è la prima rotta /cron/ che
                          può cancellare dati. Modo predefinito «spento» = conta e basta.
"""
import os, hmac, json
from flask import Blueprint, request, jsonify

bp_cron = Blueprint("cron", __name__)


def _auth():
    s = request.args.get("s", "")
    return hmac.compare_digest(str(s), str(os.environ.get("ADMIN_SECRET") or ""))


@bp_cron.route("/cron/ricarica-free")
def ricarica_free():
    """Ricarica settimanale: rimuove 1 riga di trial_chat per ogni device/user che ha
    esaurito (5 chat), così tornano ad avere 1 domanda. Costo API zero: incentiva il ritorno.
    Da schedulare ogni lunedì mattina su cron-job.org."""
    if not _auth():
        return "Forbidden", 403
    from db import _get_conn, _release_conn
    conn = _get_conn()
    try:
        cur = conn.cursor()
        # per ogni device_id che ha >=5 righe, cancella la più vecchia (torna a 4 = 1 domanda libera)
        # uso una CTE per trovare le righe più vecchie dei "pieni".
        cur.execute("""
            WITH pieni AS (
                SELECT device_id FROM trial_chat
                WHERE device_id IS NOT NULL
                GROUP BY device_id HAVING COUNT(*) >= 5
            ),
            da_togliere AS (
                SELECT t.id FROM trial_chat t
                JOIN pieni p ON p.device_id = t.device_id
                WHERE t.id IN (
                    SELECT MIN(id) FROM trial_chat t2
                    WHERE t2.device_id = t.device_id
                )
            )
            DELETE FROM trial_chat WHERE id IN (SELECT id FROM da_togliere)
        """)
        n_device = cur.rowcount
        # stesso per user_id (utenti registrati non paganti)
        cur.execute("""
            WITH pieni AS (
                SELECT user_id FROM trial_chat
                WHERE user_id IS NOT NULL
                GROUP BY user_id HAVING COUNT(*) >= 5
            ),
            da_togliere AS (
                SELECT t.id FROM trial_chat t
                JOIN pieni p ON p.user_id = t.user_id
                WHERE t.id IN (
                    SELECT MIN(id) FROM trial_chat t2 WHERE t2.user_id = t.user_id
                )
            )
            DELETE FROM trial_chat WHERE id IN (SELECT id FROM da_togliere)
        """)
        n_user = cur.rowcount
        conn.commit()
        return jsonify({"ok": True, "ricaricati_device": n_device, "ricaricati_user": n_user})
    except Exception as e:
        conn.rollback()
        return jsonify({"errore": str(e)}), 500
    finally:
        _release_conn(conn)


@bp_cron.route("/cron/diario-settimanale")
def diario_settimanale():
    """Riepilogo domenicale 'Diario del Banco': per ogni utente con email che ha salvato
    misure nell'ultima settimana, manda un'email col conteggio. Retention.
    Da schedulare ogni domenica sera su cron-job.org.
    NOTA: le misure sono per device_id (non sempre legate a un'email), quindi l'invio
    riguarda gli utenti REGISTRATI che hanno un device collegato. Difensivo."""
    if not _auth():
        return "Forbidden", 403
    from db import _get_conn, _release_conn
    conn = _get_conn()
    inviate = 0
    try:
        cur = conn.cursor()
        # conteggio misure ultima settimana per device
        cur.execute("""
            SELECT device_id, COUNT(*) AS n
            FROM misure_salvate
            WHERE creato_il >= NOW() - INTERVAL '7 days'
            GROUP BY device_id
        """)
        conteggi = cur.fetchall()
        # per ora restituisco solo il riepilogo aggregato (l'invio email per-device
        # richiede il mapping device->email che non è sempre disponibile).
        # Quando il frontend legherà device_id all'account, qui parte l'email vera.
        totale_misure = sum(int(r[1]) for r in conteggi) if conteggi else 0
        device_attivi = len(conteggi)
        cur.close()
        return jsonify({"ok": True, "device_attivi_settimana": device_attivi,
                        "totale_misure_settimana": totale_misure,
                        "email_inviate": inviate,
                        "nota": "invio email attivo quando device_id sarà legato all'account"})
    except Exception as e:
        return jsonify({"errore": str(e)}), 500
    finally:
        _release_conn(conn)


# ─────────────────────────── conservazione 90 giorni ───────────────────────────

def _auth_intestazione():
    """Come _admin_solo_header (routes/admin.py): stesso ADMIN_SECRET, confronto a tempo
    costante, ma SOLO dall'intestazione X-Admin-Secret. ?s= nell'indirizzo non basta."""
    segreto = os.environ.get("ADMIN_SECRET") or ""
    dato = request.headers.get("X-Admin-Secret", "")
    if not segreto or not dato:
        return False
    return hmac.compare_digest(str(dato), str(segreto))


def _risposta(corpo, stato):
    r = jsonify(corpo)
    r.status_code = stato
    r.headers["Cache-Control"] = "no-store"
    return r


def _scrivi_registro(report):
    """Una riga in app_logs (solo numeri e testi fissi, user_id NULL). Mai in modo spento:
    in quel modo la rotta non scrive niente nel database."""
    try:
        import oss
        oss.log_write("INFO", "/cron/conservazione", None,
                      "MATTER_CONSERVAZIONE " + json.dumps(report, sort_keys=True), None,
                      report.get("durata_ms"))
    except Exception:
        pass


@bp_cron.route("/cron/conservazione", methods=["POST"])
def conservazione_90():
    """Regola dei 90 giorni (spec 22/12). Chiamata da cron-job.org (POST + X-Admin-Secret).
    CONSERVAZIONE_MODO: spento (predefinito, anche se manca o è sconosciuto) = solo conteggi;
    con_attesi = esegue solo con attesi = riga 99 del dry-run dello stesso giorno;
    automatico = esegue con il tetto CONSERVAZIONE_MAX_RIGHE (5.000)."""
    if not _auth_intestazione():
        return _risposta({"errore": "non autorizzato"}, 403)
    import conservazione as cons
    modo, sconosciuto = cons.leggi_modo(os.environ.get("CONSERVAZIONE_MODO"))
    tetto = cons.leggi_tetto(os.environ.get("CONSERVAZIONE_MAX_RIGHE"))
    attesi = None
    if modo == "con_attesi":
        corpo = request.get_json(silent=True) if request.is_json else None
        testo = (corpo or {}).get("attesi") if isinstance(corpo, dict) else request.form.get("attesi")
        attesi = cons.leggi_attesi(testo)
        if attesi is None:
            return _risposta({"errore": "attesi mancante o non valido: nessun passo eseguito",
                              "modo": modo}, 400)

    from config import DATABASE_URL
    from db import _get_conn, _release_conn
    if not DATABASE_URL:
        return _risposta({"errore": "database non disponibile"}, 503)
    try:
        conn = _get_conn()
    except Exception as e:
        print(f"MATTER_CONSERVAZIONE {json.dumps({'esito': 'db_non_disponibile', 'errore': type(e).__name__})}",
              flush=True)
        return _risposta({"errore": "database non disponibile"}, 503)
    try:
        report = cons.esegui_giro(conn, modo=modo, attesi=attesi, tetto=tetto)
    except Exception as e:
        # solo il tipo: il messaggio del driver può contenere parametri
        report = {"esito": "errore", "modo": modo, "errore": type(e).__name__, "passi": []}
    finally:
        _release_conn(conn)
    if sconosciuto:
        report["modo_sconosciuto"] = True
    print("MATTER_CONSERVAZIONE " + json.dumps(report, sort_keys=True), flush=True)
    if report.get("esito") == "gia_in_corso":
        return _risposta(report, 409)
    if modo != "spento":
        _scrivi_registro(report)
    if report.get("esito") == "errore":
        return _risposta(report, 503)
    return _risposta(report, 500 if cons.da_segnalare(report) else 200)
