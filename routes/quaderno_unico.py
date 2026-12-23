# ============================================================
# QUADERNO UNICO — il collante: un solo archivio su identita' (user o device)
# dove OGNI funzione salva il suo risultato in modo riproducibile e riapribile.
# Contratto (SPEC-QUADERNO-UNICO): identita' + classificazione + contenuto riproducibile
# + provenienza + relazione (parent_id) + ciclo di vita.
# NB: utenti.id e' SERIAL (intero) nel DB reale -> identita' come (chiave_tipo, chiave),
# coerente con stato.py, cosi' funziona anche per utenti device-only (non loggati).
# Questa e' la FONDAZIONE: non fa migrazione distruttiva dei 3 store vecchi
# (quella arriva DOPO, superato il test di accettazione). Qui: schema + CRUD del ciclo di vita.
# ============================================================
import os
import json
import uuid

from flask import Blueprint, request, jsonify
from utils import device_id_valido

try:
    from db import _get_conn, _release_conn
except Exception:  # pragma: no cover
    _get_conn = _release_conn = None

bp_quaderno2 = Blueprint("quaderno_unico", __name__)

FUNZIONE_VER = "quaderno-1.0"


def _chiave():
    """(tipo, chiave) con tipo in {'user','device'} o (None,None). Riusa la logica di stato.py.
    Nessuno spostamento automatico: le voci anonime del dispositivo passano sull'account solo
    con il sì dell'utente (vedi /v1/quaderno2/dispositivo più sotto)."""
    return _chiave_base()


def _chiave_base():
    """(tipo, chiave) dalla richiesta, senza spostamenti (logica di stato._chiave_utente)."""
    try:
        from routes.stato import _chiave_utente
    except Exception:
        try:
            from stato import _chiave_utente
        except Exception:
            _chiave_utente = None
    if _chiave_utente:
        try:
            return _chiave_utente()
        except Exception:
            pass
    # fallback minimale
    tok = request.headers.get("X-Token", "").strip()
    dev = device_id_valido(request.headers.get("X-Device-Id"))
    if dev:
        return ("device", dev)
    if tok:
        return ("user", tok)
    return (None, None)


def _init(cur):
    cur.execute("""
        CREATE TABLE IF NOT EXISTS quaderno_record (
            id            TEXT PRIMARY KEY,
            chiave_tipo   TEXT NOT NULL,          -- 'user' | 'device'
            chiave        TEXT NOT NULL,          -- user_id (stringa) o device_id
            creato_at     TIMESTAMPTZ DEFAULT NOW(),
            modificato_at TIMESTAMPTZ DEFAULT NOW(),
            porta         TEXT,                   -- atlante | banco | causa | laboratorio | quaderno
            funzione      TEXT NOT NULL,          -- idratazione | composer | ricetta_ai | misura ...
            tipo          TEXT NOT NULL,          -- ricetta | misura | grafo | esperimento | calcolo
            titolo        TEXT NOT NULL,
            lingua        TEXT DEFAULT 'it',
            parent_id     TEXT,                   -- relazione gerarchica (es. ricetta <- calcolo Banco)
            stato_input   JSONB NOT NULL,         -- per RIPRODURRE (quantita' strutturate {valore,unita})
            stato_output  JSONB NOT NULL,         -- il risultato
            provenienza   JSONB,                  -- {fonti, formule, versione_motore, stato_dato}
            ai_metadata   JSONB,                  -- {model, tokens, costo}
            note_lab      TEXT,                   -- evidenza empirica al banco
            archiviato    BOOLEAN DEFAULT FALSE
        )
    """)
    cur.execute("""CREATE INDEX IF NOT EXISTS idx_quaderno2_identita
                   ON quaderno_record(chiave_tipo, chiave, porta)""")
    cur.execute("""CREATE INDEX IF NOT EXISTS idx_quaderno2_parent
                   ON quaderno_record(parent_id)""")


def _conn():
    if _get_conn:
        return _get_conn(), True
    import psycopg2
    return psycopg2.connect(os.environ["DATABASE_URL"]), False


def _blocca_identita(cur, tipo_id, chiave):
    """PRIMA istruzione della transazione di una scrittura nel Quaderno (e nelle viste che lo
    riusano: listino, misura sensoriale). None = si può scrivere (per 'user' l'account resta
    bloccato contro la cancellazione fino al commit); altrimenti la risposta 401 da dare,
    senza scrivere nulla: l'account è stato cancellato dopo la verifica del token.
    Vedi routes/stato.puo_scrivere e auth.blocca_account (revisore 19/12 sera)."""
    try:
        from routes.stato import puo_scrivere, ACCOUNT_NON_ATTIVO
    except Exception:
        from stato import puo_scrivere, ACCOUNT_NON_ATTIVO
    if puo_scrivere(cur, tipo_id, chiave):
        return None
    return jsonify(ACCOUNT_NON_ATTIVO), 401


def _chiudi(conn, pooled):
    try:
        if pooled and _release_conn:
            _release_conn(conn)
        else:
            conn.close()
    except Exception:
        pass


@bp_quaderno2.route("/v1/quaderno2/salva", methods=["POST"])
def salva():
    tipo_id, chiave = _chiave()
    if not tipo_id:
        return jsonify({"errore": "identita' mancante (serve X-Token o X-Device-Id)"}), 401
    d = request.get_json(force=True, silent=True) or {}
    obbligatori = ("funzione", "tipo", "titolo", "stato_input", "stato_output")
    mancanti = [k for k in obbligatori if k not in d or d.get(k) in (None, "")]
    if mancanti:
        return jsonify({"errore": "campi mancanti", "mancanti": mancanti}), 400
    rid = "qr-" + uuid.uuid4().hex[:24]
    conn = None; pooled = False
    try:
        conn, pooled = _conn()
        cur = conn.cursor()
        esito = _blocca_identita(cur, tipo_id, chiave)
        if esito:
            conn.rollback()
            return esito
        _init(cur)
        cur.execute("""INSERT INTO quaderno_record
            (id, chiave_tipo, chiave, porta, funzione, tipo, titolo, lingua, parent_id,
             stato_input, stato_output, provenienza, ai_metadata, note_lab)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (rid, tipo_id, str(chiave), d.get("porta"), d["funzione"], d["tipo"], d["titolo"],
             d.get("lingua", "it"), d.get("parent_id"),
             json.dumps(d["stato_input"], ensure_ascii=False),
             json.dumps(d["stato_output"], ensure_ascii=False),
             json.dumps(d.get("provenienza"), ensure_ascii=False) if d.get("provenienza") is not None else None,
             json.dumps(d.get("ai_metadata"), ensure_ascii=False) if d.get("ai_metadata") is not None else None,
             d.get("note_lab")))
        conn.commit(); cur.close()
        return jsonify({"ok": True, "id": rid})
    except Exception as e:
        try:
            if conn: conn.rollback()
        except Exception:
            pass
        return jsonify({"errore": str(e)[:160]}), 500
    finally:
        if conn: _chiudi(conn, pooled)


def _riga(row, cols):
    return {c: row[i] for i, c in enumerate(cols)}


@bp_quaderno2.route("/v1/quaderno2/<rid>", methods=["GET"])
def apri(rid):
    """Riapri un record — SOLO se appartiene all'identita' corrente (no accesso incrociato)."""
    tipo_id, chiave = _chiave()
    if not tipo_id:
        return jsonify({"errore": "identita' mancante"}), 401
    conn = None; pooled = False
    try:
        conn, pooled = _conn()
        cur = conn.cursor(); _init(cur)
        cols = ["id", "chiave_tipo", "chiave", "creato_at", "modificato_at", "porta", "funzione",
                "tipo", "titolo", "lingua", "parent_id", "stato_input", "stato_output",
                "provenienza", "ai_metadata", "note_lab", "archiviato"]
        cur.execute(f"""SELECT {','.join(cols)} FROM quaderno_record
                        WHERE id=%s AND chiave_tipo=%s AND chiave=%s""", (rid, tipo_id, str(chiave)))
        row = cur.fetchone(); cur.close()
        if not row:
            return jsonify({"trovato": False}), 404
        rec = _riga(row, cols)
        for k in ("creato_at", "modificato_at"):
            rec[k] = rec[k].isoformat() if rec[k] else None
        return jsonify({"trovato": True, "record": rec})
    except Exception as e:
        return jsonify({"errore": str(e)[:160]}), 500
    finally:
        if conn: _chiudi(conn, pooled)


@bp_quaderno2.route("/v1/quaderno2/lista", methods=["GET"])
def lista():
    tipo_id, chiave = _chiave()
    if not tipo_id:
        return jsonify({"errore": "identita' mancante"}), 401
    porta = request.args.get("porta")
    conn = None; pooled = False
    try:
        conn, pooled = _conn()
        cur = conn.cursor(); _init(cur)
        q = """SELECT id, porta, funzione, tipo, titolo, creato_at, modificato_at, parent_id, archiviato
               FROM quaderno_record WHERE chiave_tipo=%s AND chiave=%s AND archiviato=FALSE"""
        params = [tipo_id, str(chiave)]
        if porta:
            q += " AND porta=%s"; params.append(porta)
        q += " ORDER BY modificato_at DESC LIMIT 200"
        cur.execute(q, params)
        out = []
        for r in cur.fetchall():
            out.append({"id": r[0], "porta": r[1], "funzione": r[2], "tipo": r[3], "titolo": r[4],
                        "creato_at": r[5].isoformat() if r[5] else None,
                        "modificato_at": r[6].isoformat() if r[6] else None,
                        "parent_id": r[7], "archiviato": r[8]})
        cur.close()
        return jsonify({"identita": {"tipo": tipo_id}, "n": len(out), "record": out})
    except Exception as e:
        return jsonify({"errore": str(e)[:160]}), 500
    finally:
        if conn: _chiudi(conn, pooled)


@bp_quaderno2.route("/v1/quaderno2/<rid>/aggiorna", methods=["POST"])
def aggiorna(rid):
    """Ciclo di vita: modifica titolo/stato_output/note_lab, o archivia. Solo sul proprio record."""
    tipo_id, chiave = _chiave()
    if not tipo_id:
        return jsonify({"errore": "identita' mancante"}), 401
    d = request.get_json(force=True, silent=True) or {}
    campi, valori = [], []
    if "titolo" in d: campi.append("titolo=%s"); valori.append(d["titolo"])
    if "stato_output" in d: campi.append("stato_output=%s"); valori.append(json.dumps(d["stato_output"], ensure_ascii=False))
    if "note_lab" in d: campi.append("note_lab=%s"); valori.append(d["note_lab"])
    if "archiviato" in d: campi.append("archiviato=%s"); valori.append(bool(d["archiviato"]))
    if not campi:
        return jsonify({"errore": "niente da aggiornare"}), 400
    campi.append("modificato_at=NOW()")
    conn = None; pooled = False
    try:
        conn, pooled = _conn()
        cur = conn.cursor(); _init(cur)
        valori += [rid, tipo_id, str(chiave)]
        cur.execute(f"""UPDATE quaderno_record SET {','.join(campi)}
                        WHERE id=%s AND chiave_tipo=%s AND chiave=%s""", valori)
        n = cur.rowcount
        conn.commit(); cur.close()
        if n == 0:
            return jsonify({"ok": False, "nota": "record non trovato per questa identita'"}), 404
        return jsonify({"ok": True, "aggiornati": n})
    except Exception as e:
        try:
            if conn: conn.rollback()
        except Exception:
            pass
        return jsonify({"errore": str(e)[:160]}), 500
    finally:
        if conn: _chiudi(conn, pooled)


# ============================================================
# VOCI ANONIME DEL DISPOSITIVO → ACCOUNT, SOLO CON IL SÌ (revisore 23/12, PR #835 giro 2)
# Su un telefono condiviso le voci scritte senza accesso possono essere di un'altra persona:
# non passano mai da sole all'account di chi accede. La pagina (Account, Quaderno) chiede:
#   GET  /v1/quaderno2/dispositivo         quante voci anonime ha questo telefono (e le prime)
#   POST /v1/quaderno2/dispositivo/sposta  il «Sì, sono mie»: le sposta sull'account
# Il «No» non tocca il server: la pagina lo ricorda su questo telefono per questo account.
# Identità: SOLO il token nell'intestazione X-Token (mai nel corpo) + X-Device-Id UUID.
# Protezione da richieste di altri siti, come il resto dell'app: il token sta nel localStorage
# e viaggia in un'intestazione (nessun cookie da sfruttare; X-Token non è tra le intestazioni
# ammesse dal CORS di app.py), in più il POST vuole un corpo JSON e, se il browser manda
# Origin, deve essere lo stesso sito.
# ============================================================
import hashlib
from urllib.parse import urlparse

_MAX_ELENCO = 5


def _utente_e_dispositivo():
    """(user_id, device_id) o None al posto di ciò che manca. Token solo dall'intestazione."""
    try:
        from auth import _utente_da_token
    except Exception:  # pragma: no cover
        _utente_da_token = None
    tok = (request.headers.get("X-Token") or "").strip()
    uid = _utente_da_token(tok) if (tok and _utente_da_token) else None
    dev = device_id_valido(request.headers.get("X-Device-Id"), uuid=True) or None
    return uid, dev


def _stesso_sito():
    origine = request.headers.get("Origin")
    if not origine:
        return True
    try:
        return urlparse(origine).netloc == request.host
    except Exception:
        return False


def _voci_dispositivo(cur, dev):
    """(n, prime voci [{titolo, data}], firma) delle voci anonime del dispositivo. Le archiviate
    contano e si spostano anche loro (sono dati di chi le ha scritte); l'elenco mostra le altre."""
    cur.execute("SELECT to_regclass('quaderno_record') IS NOT NULL")
    r = cur.fetchone()
    if not (r and r[0]):
        return 0, [], _firma([])
    cur.execute("""SELECT id, titolo, modificato_at, archiviato FROM quaderno_record
                   WHERE chiave_tipo='device' AND chiave=%s
                   ORDER BY modificato_at DESC""", (dev,))
    righe = cur.fetchall()
    elenco = [{"titolo": t, "data": m.isoformat() if m else None}
              for (_i, t, m, arch) in righe if not arch][:_MAX_ELENCO]
    return len(righe), elenco, _firma([x[0] for x in righe])


def _firma(ids):
    """Impronta dell'insieme di voci mostrato: se cambia, la domanda si rifà."""
    return hashlib.sha256("|".join(sorted(ids)).encode("utf-8")).hexdigest()[:16]


@bp_quaderno2.route("/v1/quaderno2/dispositivo", methods=["GET"])
def voci_dispositivo():
    uid, dev = _utente_e_dispositivo()
    if not uid:
        return jsonify({"errore": "serve l'accesso (X-Token)"}), 401
    if not dev:
        return jsonify({"n": 0, "voci": [], "firma": _firma([]), "account": str(uid)})
    conn = None; pooled = False
    try:
        conn, pooled = _conn()
        cur = conn.cursor()
        n, elenco, firma = _voci_dispositivo(cur, dev)
        conn.rollback(); cur.close()
        return jsonify({"n": n, "voci": elenco, "altre": max(n - len(elenco), 0),
                        "firma": firma, "account": str(uid)})
    except Exception as e:
        return jsonify({"errore": str(e)[:160]}), 500
    finally:
        if conn: _chiudi(conn, pooled)


@bp_quaderno2.route("/v1/quaderno2/dispositivo/sposta", methods=["POST"])
def sposta_voci_dispositivo():
    """«Sì, sono mie: spostale». Body JSON {firma}: l'impronta delle voci che l'utente ha visto.
    Se nel frattempo sono cambiate → 409 con lo stato nuovo, niente spostato. Una transazione:
    prima istruzione il blocco dell'account (cancellazione in corso → 401, niente scritto),
    poi l'UPDATE (id invariati). Idempotente: senza più voci risponde ok con 0."""
    if not _stesso_sito():
        return jsonify({"errore": "richiesta da un altro sito"}), 403
    if not request.is_json:
        return jsonify({"errore": "serve un corpo JSON"}), 415
    uid, dev = _utente_e_dispositivo()
    if not uid:
        return jsonify({"errore": "serve l'accesso (X-Token)"}), 401
    if not dev:
        return jsonify({"errore": "X-Device-Id mancante o non valido"}), 400
    d = request.get_json(silent=True) or {}
    conn = None; pooled = False
    try:
        conn, pooled = _conn()
        cur = conn.cursor()
        esito = _blocca_identita(cur, "user", str(uid))
        if esito:
            conn.rollback()
            return esito
        n, elenco, firma = _voci_dispositivo(cur, dev)
        if n == 0:
            conn.rollback()
            return jsonify({"ok": True, "spostate": 0})
        if d.get("firma") != firma:
            conn.rollback()
            return jsonify({"ok": False, "codice": "voci_cambiate", "n": n, "voci": elenco,
                            "altre": max(n - len(elenco), 0), "firma": firma}), 409
        cur.execute("""UPDATE quaderno_record SET chiave_tipo='user', chiave=%s
                       WHERE chiave_tipo='device' AND chiave=%s""", (str(uid), dev))
        spostate = max(cur.rowcount or 0, 0)
        conn.commit(); cur.close()
        return jsonify({"ok": True, "spostate": spostate})
    except Exception as e:
        try:
            if conn: conn.rollback()
        except Exception:
            pass
        return jsonify({"errore": str(e)[:160]}), 500
    finally:
        if conn: _chiudi(conn, pooled)
