# Salvataggio conversazioni della chat, legate all'ACCOUNT (user_id dal token).
# Additivo: non tocca /chiedi né /chiedi/stream. Il frontend chiama /salva a fine
# risposta (solo se loggato), e lista/riapre dalla barra. Messaggi come JSONB nella
# riga della conversazione (lunghezze da chat: niente seconda tabella).
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import json
import uuid
from flask import Blueprint, request, jsonify

from db import _get_conn, _release_conn
from auth import _utente_da_token, blocca_account

bp_conv = Blueprint("conversazioni", __name__)

_DDL = """
CREATE TABLE IF NOT EXISTS conversazioni (
    id            TEXT PRIMARY KEY,
    user_id       TEXT NOT NULL,
    titolo        TEXT,
    messaggi      JSONB NOT NULL DEFAULT '[]'::jsonb,
    creato_il     TIMESTAMPTZ NOT NULL DEFAULT NOW(),
    aggiornato_il TIMESTAMPTZ NOT NULL DEFAULT NOW()
);
CREATE INDEX IF NOT EXISTS idx_conv_user ON conversazioni (user_id, aggiornato_il DESC);
"""


def _user():
    """user_id dal token (X-Token o body.token), come TESTO. None = anonimo → non si salva.

    Come testo perché conversazioni.user_id è TEXT e _utente_da_token restituisce l'intero di
    utenti.id: con l'intero, Postgres rifiuta «user_id = 1» (text = integer). L'INSERT passava
    (conversione implicita in assegnazione), ma elenco, riapertura, eliminazione e il secondo
    scambio di una conversazione (UPDATE … WHERE user_id = …) finivano in errore 500: lo storico
    di Chiedi non si rileggeva mai (verifica da utente C9, 23/12)."""
    # mai dall'indirizzo (?token=): finirebbe nei log HTTP e nella cronologia (audit R14)
    tok = (request.headers.get("X-Token", "")
           or (request.get_json(silent=True) or {}).get("token", "")).strip()
    uid = _utente_da_token(tok) if tok else None
    return str(uid) if uid is not None else None


def _titolo_da(domanda):
    t = (domanda or "").strip().replace("\n", " ")
    return (t[:57] + "…") if len(t) > 58 else (t or "Conversazione")


@bp_conv.route("/v1/conversazioni/salva", methods=["POST"])
def salva():
    """Append di uno scambio (domanda + risposta) alla conversazione dell'utente.
    body: {conversazione_id?: str|null, domanda: str, risposta: str, fonte?: str}.
    Anonimo o campi vuoti → {saltato:true} (non è un errore: niente storico senza account)."""
    uid = _user()
    if not uid:
        return jsonify({"saltato": True, "motivo": "non loggato"}), 200
    d = request.get_json(silent=True) or {}
    domanda = (d.get("domanda") or "").strip()
    risposta = (d.get("risposta") or "").strip()
    fonte = (d.get("fonte") or "").strip() or None
    cid = (d.get("conversazione_id") or "").strip() or None
    if not domanda or not risposta:
        return jsonify({"saltato": True, "motivo": "scambio vuoto"}), 200
    nuovi = [
        {"ruolo": "utente", "testo": domanda},
        {"ruolo": "matter", "testo": risposta, "fonte": fonte},
    ]
    conn = None
    try:
        conn = _get_conn()
        cur = conn.cursor()
        # prima istruzione: l'account esiste ancora? Se è stato cancellato dopo la verifica
        # del token, non si scrive nulla (corsa con la cancellazione, revisore 19/12 sera).
        if not blocca_account(cur, uid):
            conn.rollback()
            return jsonify({"saltato": True, "motivo": "account non attivo"}), 200
        cur.execute(_DDL)
        if cid:
            # append solo se la conversazione è dell'utente (sicurezza: niente scrittura altrui)
            cur.execute(
                """UPDATE conversazioni
                   SET messaggi = messaggi || %s::jsonb, aggiornato_il = NOW()
                   WHERE id = %s AND user_id = %s
                   RETURNING titolo""",
                (json.dumps(nuovi, ensure_ascii=False), cid, uid))
            row = cur.fetchone()
            if not row:
                # id non valido o non dell'utente → creo una nuova invece di fallire
                cid = None
            else:
                titolo = row[0]
        if not cid:
            cid = "conv-" + uuid.uuid4().hex[:12]
            titolo = _titolo_da(domanda)
            cur.execute(
                """INSERT INTO conversazioni (id, user_id, titolo, messaggi)
                   VALUES (%s, %s, %s, %s::jsonb)""",
                (cid, uid, titolo, json.dumps(nuovi, ensure_ascii=False)))
        conn.commit()
        cur.close()
        return jsonify({"conversazione_id": cid, "titolo": titolo})
    except Exception as e:
        try:
            if conn:
                conn.rollback()
        except Exception:
            pass
        return jsonify({"errore": _testo_errore(e)}), 500
    finally:
        try:
            if conn:
                _release_conn(conn)
        except Exception:
            pass


@bp_conv.route("/v1/conversazioni", methods=["GET"])
def lista():
    """Elenco conversazioni dell'utente, più recenti prima. [{id, titolo, aggiornato_il, n}]."""
    uid = _user()
    if not uid:
        return jsonify({"conversazioni": []})
    try:
        limite = int(request.args.get("limite", "60"))
    except ValueError:
        limite = 60
    limite = max(1, min(limite, 200))
    conn = None
    try:
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute(_DDL)
        cur.execute(
            """SELECT id, titolo, aggiornato_il, jsonb_array_length(messaggi)
               FROM conversazioni WHERE user_id = %s
               ORDER BY aggiornato_il DESC LIMIT %s""",
            (uid, limite))
        out = [{"id": r[0], "titolo": r[1],
                "aggiornato_il": r[2].isoformat() if r[2] else None,
                "n": r[3]} for r in cur.fetchall()]
        cur.close()
        return jsonify({"conversazioni": out})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e), "conversazioni": []}), 500
    finally:
        try:
            if conn:
                _release_conn(conn)
        except Exception:
            pass


@bp_conv.route("/v1/conversazioni/<cid>", methods=["GET"])
def apri(cid):
    """Messaggi di una conversazione dell'utente. {titolo, messaggi:[{ruolo,testo,fonte}]}."""
    uid = _user()
    if not uid:
        return jsonify({"errore": "non loggato"}), 401
    conn = None
    try:
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute(_DDL)
        cur.execute(
            "SELECT titolo, messaggi FROM conversazioni WHERE id = %s AND user_id = %s",
            (cid, uid))
        row = cur.fetchone()
        cur.close()
        if not row:
            return jsonify({"errore": "non trovata"}), 404
        msg = row[1] if isinstance(row[1], list) else (json.loads(row[1]) if row[1] else [])
        return jsonify({"conversazione_id": cid, "titolo": row[0], "messaggi": msg})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500
    finally:
        try:
            if conn:
                _release_conn(conn)
        except Exception:
            pass


@bp_conv.route("/v1/conversazioni/<cid>", methods=["DELETE"])
def elimina(cid):
    """Elimina una conversazione dell'utente (solo la propria)."""
    uid = _user()
    if not uid:
        return jsonify({"errore": "non loggato"}), 401
    conn = None
    try:
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute(_DDL)
        cur.execute("DELETE FROM conversazioni WHERE id = %s AND user_id = %s", (cid, uid))
        eliminata = cur.rowcount
        conn.commit()
        cur.close()
        return jsonify({"eliminata": bool(eliminata)})
    except Exception as e:
        try:
            if conn:
                conn.rollback()
        except Exception:
            pass
        return jsonify({"errore": _testo_errore(e)}), 500
    finally:
        try:
            if conn:
                _release_conn(conn)
        except Exception:
            pass
