"""Esperimenti pratici 'provalo stasera' collegati al Quaderno.
- GET /v1/esperimenti/elenco → i fenomeni che la pagina può aprire con un esperimento vero
  (lista + totale dallo STESSO calcolo: il numero mostrato in Impara è len(lista)).
- GET /v1/esperimento/<fenomeno_id> → l'esperimento pratico del fenomeno.
- POST /v1/esperimento/completa → salva nel Quaderno (quaderno_record, la tabella che il
  Quaderno legge) e in esperimenti_completati (contesto della chat ed export dei dati).
- GET /v1/esperimento/miei → gli esperimenti provati da questo dispositivo.

Collaudo 22-12: prima «Salvato nel Quaderno ✓» scriveva solo in esperimenti_completati, che il
Quaderno non legge (legge quaderno_record via /v1/quaderno2/lista): il Quaderno restava vuoto."""
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import json
import re

from flask import Blueprint, request, jsonify
from db import _get_conn, _release_conn
from utils import device_id_valido
from config import DATABASE_URL

bp_exp = Blueprint("esperimenti", __name__)

# Esperimenti con un errore nei DATI (tabella esperimenti_pratici): NON si toccano da qui.
# Restano nascosti in presentazione (elenco, apertura, salvataggio) finché un lotto separato
# non corregge il testo nel DB. Chiave = fenomeno_id, valore = perché è nascosto.
ESPERIMENTI_NASCOSTI = {
    "fen-crioscopia": (
        "Il testo dice che la base di gelato col sale congela prima (15-20 minuti contro 40). "
        "È il contrario: il sale abbassa il punto di congelamento, quindi una soluzione salata "
        "congela a temperatura più bassa (e, nello stesso freezer, più tardi)."
    ),
}

# Un esperimento è «vero» se ha un testo non vuoto, il suo fenomeno è una scheda del grafo
# (Fenomeno/Tecnica, come /v1/schede-scienza) e non è nell'elenco dei nascosti.
_SQL_ELENCO = """SELECT ep.fenomeno_id, n.name, ep.disciplina
                 FROM esperimenti_pratici ep
                 JOIN nodes n ON n.id = ep.fenomeno_id AND n.type IN ('Fenomeno','Tecnica')
                 WHERE COALESCE(TRIM(ep.testo), '') <> ''
                 ORDER BY LOWER(n.name), ep.fenomeno_id"""


def _assicura(cur):
    cur.execute("""CREATE TABLE IF NOT EXISTS esperimenti_completati (
        id SERIAL PRIMARY KEY,
        device_id TEXT NOT NULL,
        fenomeno_id TEXT NOT NULL,
        esito TEXT,
        nota TEXT,
        completato_il TIMESTAMP DEFAULT NOW()
    )""")
    cur.execute("CREATE INDEX IF NOT EXISTS idx_exp_dev ON esperimenti_completati(device_id)")


def elenco_esperimenti(cur):
    """L'UNICO calcolo dei fenomeni con un esperimento apribile: lista di
    {slug, nome, disciplina}. Il conteggio è len() di questa lista."""
    cur.execute(_SQL_ELENCO)
    out, visti = [], set()
    for fid, nome, disciplina in cur.fetchall():
        if fid in ESPERIMENTI_NASCOSTI or fid in visti:
            continue
        visti.add(fid)
        out.append({"slug": fid, "nome": nome, "disciplina": disciplina or ""})
    return out


def _esperimento(cur, fenomeno_id):
    """(testo, disciplina, quantitativo, nome) dell'esperimento apribile, oppure None.
    Stesse regole di elenco_esperimenti: testo non vuoto, scheda nel grafo, non nascosto."""
    if fenomeno_id in ESPERIMENTI_NASCOSTI:
        return None
    cur.execute("""SELECT ep.testo, ep.disciplina, ep.quantitativo, n.name
                   FROM esperimenti_pratici ep
                   JOIN nodes n ON n.id = ep.fenomeno_id AND n.type IN ('Fenomeno','Tecnica')
                   WHERE ep.fenomeno_id=%s AND COALESCE(TRIM(ep.testo), '') <> ''
                   LIMIT 1""", (fenomeno_id,))
    return cur.fetchone()


@bp_exp.route("/v1/esperimenti/elenco", methods=["GET"])
def get_elenco():
    """I fenomeni che /esperimenti può aprire con un esperimento vero. totale = len(esperimenti)."""
    if not DATABASE_URL:
        return jsonify({"esperimenti": [], "totale": 0})
    conn = _get_conn()
    try:
        cur = conn.cursor()
        lista = elenco_esperimenti(cur)
        cur.close()
        return jsonify({"esperimenti": lista, "totale": len(lista)})
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        # Onestà dei dati: errore DB -> 500 (la pagina non mostra un numero inventato).
        return jsonify({"esperimenti": [], "errore": _testo_errore(e)}), 500
    finally:
        _release_conn(conn)


@bp_exp.route("/v1/esperimento/<fenomeno_id>", methods=["GET"])
def get_esperimento(fenomeno_id):
    """Restituisce l'esperimento pratico di un fenomeno (dalla tabella esperimenti_pratici)."""
    if not DATABASE_URL:
        return jsonify({"esperimento": None})
    if fenomeno_id in ESPERIMENTI_NASCOSTI:
        return jsonify({"esperimento": None, "in_revisione": True,
                        "nota": "esperimento in revisione: il testo va corretto"})
    conn = _get_conn()
    try:
        cur = conn.cursor()
        r = _esperimento(cur, fenomeno_id)
        cur.close()
        if not r:
            return jsonify({"esperimento": None, "nota": "nessun esperimento per questo fenomeno"})
        return jsonify({"esperimento": r[0], "disciplina": r[1], "quantitativo": r[2],
                        "fenomeno_id": fenomeno_id, "nome": r[3]})
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        # Onestà dei dati: errore DB/server -> 500 (il "nessun esperimento" valido resta 200 sopra).
        return jsonify({"esperimento": None, "errore": _testo_errore(e)}), 500
    finally:
        _release_conn(conn)


def _testo_semplice(t):
    """Il testo dell'esperimento senza i segni di markdown (#, **): il Quaderno mostra testo puro."""
    righe = []
    for riga in (t or "").splitlines():
        riga = re.sub(r"^\s*#{1,6}\s*", "", riga).replace("**", "")
        righe.append(riga.rstrip())
    return "\n".join(righe).strip()


@bp_exp.route("/v1/esperimento/completa", methods=["POST"])
def completa_esperimento():
    """Segna un esperimento come provato e lo salva DAVVERO nel Quaderno.
    Body: {fenomeno_id, esito?, nota?}. Identità: X-Device-Id (UUID), come la pagina /quaderno;
    l'identità del record la decide lo stesso codice del Quaderno (routes/quaderno_unico._chiave)."""
    if not DATABASE_URL:
        # POST che deve scrivere nel Quaderno: senza DB non riesce -> 503, non 200.
        return jsonify({"errore": "db non disponibile"}), 503
    from routes.quaderno_unico import _chiave, _init as _init_quaderno, _blocca_identita
    import uuid
    body = request.get_json(silent=True) or {}
    fenomeno_id = (body.get("fenomeno_id") or "").strip()
    device_id = (device_id_valido(request.headers.get("X-Device-Id"), max_len=80)
                 or device_id_valido(body.get("device_id"), max_len=80))
    esito = (body.get("esito") or "").strip()[:200]
    nota = (body.get("nota") or "").strip()[:500]
    if not fenomeno_id:
        return jsonify({"errore": "fenomeno_id mancante"}), 400
    if not device_id:
        return jsonify({"errore": "device_id mancante"}), 400
    tipo_id, chiave = _chiave()
    if not tipo_id:
        return jsonify({"errore": "identità non valida per il Quaderno (serve un X-Device-Id UUID)"}), 400
    conn = _get_conn()
    try:
        cur = conn.cursor()
        bloccato = _blocca_identita(cur, tipo_id, chiave)   # prima istruzione della transazione
        if bloccato:
            conn.rollback()
            return bloccato
        exp = _esperimento(cur, fenomeno_id)
        if not exp:
            conn.rollback()
            return jsonify({"errore": "questo fenomeno non ha un esperimento pratico da segnare"}), 404
        testo_exp, disciplina, _quant, nome = exp
        parti = []
        if esito:
            parti.append("Esito: " + esito)
        parti.append("L'esperimento:\n" + _testo_semplice(testo_exp))
        rid = "qr-" + uuid.uuid4().hex[:24]
        _init_quaderno(cur)
        cur.execute("""INSERT INTO quaderno_record
            (id, chiave_tipo, chiave, porta, funzione, tipo, titolo, lingua,
             stato_input, stato_output, provenienza, note_lab)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)""",
            (rid, tipo_id, str(chiave), "impara", "esperimento", "esperimento",
             "Esperimento · " + (nome or fenomeno_id), "it",
             json.dumps({"fenomeno_id": fenomeno_id, "fenomeno": nome, "esito": esito or None},
                        ensure_ascii=False),
             json.dumps({"testo": "\n\n".join(parti), "esito": esito or None,
                         "disciplina": disciplina or None}, ensure_ascii=False),
             json.dumps({"fonte": "Provalo al banco (esperimenti_pratici)",
                         "endpoint": "/v1/esperimento/" + fenomeno_id}, ensure_ascii=False),
             nota or None))
        _assicura(cur)
        cur.execute("INSERT INTO esperimenti_completati (device_id, fenomeno_id, esito, nota) "
                    "VALUES (%s,%s,%s,%s)", (device_id, fenomeno_id, esito, nota))
        conn.commit(); cur.close()
        return jsonify({"ok": True, "id": rid, "messaggio": "Salvato nel Quaderno"})
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        # Onestà dei dati: errore DB/server -> 500. Niente finto "ok" su scrittura fallita.
        return jsonify({"errore": _testo_errore(e)}), 500
    finally:
        _release_conn(conn)


@bp_exp.route("/v1/esperimento/miei", methods=["GET"])
def miei_esperimenti():
    """Gli esperimenti completati dall'utente (per il Quaderno). device_id da header."""
    if not DATABASE_URL:
        return jsonify({"esperimenti": []})
    device_id = (device_id_valido(request.headers.get("X-Device-Id"), max_len=80)
                 or device_id_valido(request.args.get("device_id"), max_len=80))
    if not device_id:
        return jsonify({"esperimenti": []})
    conn = _get_conn()
    try:
        cur = conn.cursor()
        _assicura(cur)
        cur.execute("""SELECT ec.fenomeno_id, ec.esito, ec.nota, ec.completato_il, n.name
                       FROM esperimenti_completati ec LEFT JOIN nodes n ON n.id=ec.fenomeno_id
                       WHERE ec.device_id=%s ORDER BY ec.completato_il DESC LIMIT 30""", (device_id,))
        righe = cur.fetchall()
        conn.commit(); cur.close()
        return jsonify({"esperimenti": [
            {"fenomeno_id": r[0], "esito": r[1], "nota": r[2],
             "data": r[3].isoformat() if r[3] else None, "fenomeno": r[4]}
            for r in righe]})
    except Exception as e:
        try: conn.rollback()
        except Exception: pass
        # Onestà dei dati: errore DB/server -> 500, non 200 con lista vuota.
        return jsonify({"esperimenti": [], "errore": _testo_errore(e)}), 500
    finally:
        _release_conn(conn)
