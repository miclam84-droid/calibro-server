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
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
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
        return jsonify({"errore": _testo_errore(e)}), 500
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
        return jsonify({"errore": _testo_errore(e)}), 500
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
        return jsonify({"errore": _testo_errore(e)}), 500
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
        return jsonify({"errore": _testo_errore(e)}), 500
    finally:
        if conn: _chiudi(conn, pooled)


# ============================================================
# DATI ANONIMI DEL DISPOSITIVO → ACCOUNT, SOLO CON IL SÌ (revisore 23/12, PR #835 giro 2;
# esteso alla Memoria del banco e allo stato dei fenomeni, PR misure-consenso)
# Su un telefono condiviso i dati scritti senza accesso possono essere di un'altra persona:
# non passano mai da soli all'account di chi accede (nemmeno al login: routes/stato.py non ha
# più nessuna unione automatica). Tre tabelle, la stessa domanda:
#   quaderno_record  voci del Quaderno          id così come sono ("qr-…")
#   misure_banco     misure della Memoria       "m:<id>"            (righe mai modificate)
#   stato_fenomeni   stato/ultima misura Mirino "s:<id>@<versione>" (riga aggiornata a ogni
#                    misura: la versione = istante dell'ultima modifica, vedi _VER_STATO)
# La pagina (Account, Quaderno, Memoria del banco) chiede:
#   GET  /v1/quaderno2/dispositivo         quanti dati anonimi ha questo telefono (e i primi)
#   POST /v1/quaderno2/dispositivo/sposta  il «Sì, sono miei»: li sposta sull'account
# Il «No» non tocca il server: la pagina lo ricorda su questo telefono per questo account
# (con la firma dell'insieme di id). Il «Sì» manda gli id esatti dell'anteprima (giro 3).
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
    """(n, prime voci [{titolo, data}], firma, ids) delle voci anonime del dispositivo. Le
    archiviate contano e si spostano anche loro (sono dati di chi le ha scritte); l'elenco mostra
    le altre. `ids` = TUTTI gli id dell'anteprima: la pagina li rimanda col «sì» (vedi sotto)."""
    cur.execute("SELECT to_regclass('quaderno_record') IS NOT NULL")
    r = cur.fetchone()
    if not (r and r[0]):
        return 0, [], _firma([]), []
    cur.execute("""SELECT id, titolo, modificato_at, archiviato FROM quaderno_record
                   WHERE chiave_tipo='device' AND chiave=%s
                   ORDER BY modificato_at DESC""", (dev,))
    righe = cur.fetchall()
    elenco = [{"titolo": t, "data": m.isoformat() if m else None}
              for (_i, t, m, arch) in righe if not arch][:_MAX_ELENCO]
    ids = [x[0] for x in righe]
    return len(righe), elenco, _firma(ids), ids


# Versione di una riga di stato_fenomeni: l'istante dell'ultima modifica in microsecondi.
# /v1/misura e /v1/banco/salva aggiornano la STESSA riga (stesso id) con un valore nuovo: senza
# versione il «sì» sposterebbe anche una misura fatta dopo l'anteprima.
_VER_STATO = "COALESCE((EXTRACT(EPOCH FROM quando) * 1000000)::bigint, 0)"
_MAX_FENOMENI = 3


def _esiste(cur, tabella):
    cur.execute("SELECT to_regclass(%s) IS NOT NULL", (tabella,))
    r = cur.fetchone()
    return bool(r and r[0])


def _banco_dispositivo(cur, dev):
    """(misure, stati, ids_banco) dei dati anonimi del dispositivo fuori dal Quaderno:
    misure = {n, fenomeni (i più misurati, al massimo 3), altri}, stati = {n}; ids_banco =
    ["m:<id>", …, "s:<id>@<versione>", …]. Tabelle assenti (nascono al primo uso) = niente."""
    misure = {"n": 0, "fenomeni": [], "altri": 0}
    stati = {"n": 0}
    ids = []
    if _esiste(cur, "misure_banco"):
        cur.execute("""SELECT id, fenomeno FROM misure_banco
                       WHERE chiave_tipo='device' AND chiave=%s ORDER BY id""", (dev,))
        righe = cur.fetchall()
        conta = {}
        for i, fen in righe:
            ids.append("m:%d" % i)
            conta[fen] = conta.get(fen, 0) + 1
        ordinati = sorted(conta, key=lambda f: (-conta[f], f))
        misure = {"n": len(righe), "fenomeni": [f[:40] for f in ordinati[:_MAX_FENOMENI]],
                  "altri": max(len(ordinati) - _MAX_FENOMENI, 0)}
    if _esiste(cur, "stato_fenomeni"):
        cur.execute("SELECT id, " + _VER_STATO + """ FROM stato_fenomeni
                       WHERE chiave_tipo='device' AND chiave=%s ORDER BY id""", (dev,))
        righe = cur.fetchall()
        ids += ["s:%d@%d" % (i, v) for (i, v) in righe]
        stati = {"n": len(righe)}
    return misure, stati, ids


def _firma(ids):
    """Impronta dell'INSIEME di voci (solo gli id, ordinati): dice «queste voci», non il loro
    contenuto. Serve SOLO alla pagina per ricordare un «no» su questo telefono e rifare la domanda
    quando compaiono voci nuove. Non autorizza nessuno spostamento: il consenso sono gli id
    esatti mandati col «sì» (sposta_voci_dispositivo). Titoli e date non entrano: cambiarli non
    cambia quali voci si spostano, e una voce anonima la può modificare solo lo stesso telefono."""
    return hashlib.sha256("|".join(sorted(ids)).encode("utf-8")).hexdigest()[:16]


@bp_quaderno2.route("/v1/quaderno2/dispositivo", methods=["GET"])
def voci_dispositivo():
    uid, dev = _utente_e_dispositivo()
    if not uid:
        return jsonify({"errore": "serve l'accesso (X-Token)"}), 401
    vuoto = {"n": 0, "voci": [], "altre": 0, "ids": [], "misure": {"n": 0, "fenomeni": [], "altri": 0},
             "stati": {"n": 0}, "ids_banco": [], "totale": 0, "firma": _firma([]), "account": str(uid)}
    if not dev:
        return jsonify(vuoto)
    conn = None; pooled = False
    try:
        conn, pooled = _conn()
        cur = conn.cursor()
        n, elenco, _f, ids = _voci_dispositivo(cur, dev)
        misure, stati, ids_banco = _banco_dispositivo(cur, dev)
        conn.rollback(); cur.close()
        # "ids" resta SOLO il Quaderno: una pagina con lo script vecchio (in cache) chiede solo
        # delle voci del Quaderno e rimanda solo quelle; le misure le manda solo lo script nuovo,
        # che le mostra (ids_banco). La firma copre tutto l'insieme mostrato.
        return jsonify({"n": n, "voci": elenco, "altre": max(n - len(elenco), 0), "ids": ids,
                        "misure": misure, "stati": stati, "ids_banco": ids_banco,
                        "totale": n + misure["n"] + stati["n"],
                        "firma": _firma(ids + ids_banco), "account": str(uid)})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500
    finally:
        if conn: _chiudi(conn, pooled)


_MAX_IDS = 5000
# vincolo unico violato, serializzazione fallita, deadlock: conflitti con un'altra scrittura
_CONFLITTI = ("23505", "40001", "40P01")


def _dividi_ids(ids):
    """{"q": [id Quaderno], "m": [id misure_banco], "s": {id stato: versione}} o None se un id
    non ha la forma giusta (vedi l'intestazione di questa sezione)."""
    out = {"q": [], "m": [], "s": {}}
    for x in ids:
        if x.startswith("m:"):
            if not x[2:].isdigit():
                return None
            out["m"].append(int(x[2:]))
        elif x.startswith("s:"):
            rid, _, ver = x[2:].partition("@")
            if not (rid.isdigit() and ver.lstrip("-").isdigit()):
                return None
            out["s"][int(rid)] = int(ver)
        else:
            out["q"].append(x)
    return out


def _vince_account(acc, dev):
    """Stato dello stesso fenomeno già sull'account (acc) e sul telefono (dev), come
    (stato, quando): True se resta quello dell'account. «misurato» batte «studiato» (come
    segna_studiato, che non tocca mai una misura); a parità vince il più recente.
    I «quando» (TIMESTAMPTZ) si confrontano come datetime, non come float di timestamp()
    (riserva del revisore 25/12 su #837): il float perde i microsecondi lontano dal 1970
    (dal 2243 due istanti a 1 µs diventano lo stesso numero). Senza data = il più vecchio;
    a pari istante (o entrambi senza data) resta l'account, come prima."""
    p_acc = 1 if acc[0] == "misurato" else 0
    p_dev = 1 if dev[0] == "misurato" else 0
    if p_acc != p_dev:
        return p_acc > p_dev
    q_acc, q_dev = acc[1], dev[1]
    if q_acc is None or q_dev is None:
        return q_dev is None
    return q_acc >= q_dev


@bp_quaderno2.route("/v1/quaderno2/dispositivo/sposta", methods=["POST"])
def sposta_voci_dispositivo():
    """«Sì, sono miei: spostali». Body JSON {ids}: gli id ESATTI dell'anteprima che l'utente ha
    confermato (Quaderno, "m:…" misure del banco, "s:…@versione" stato dei fenomeni). Si
    spostano SOLO quelli (giro 3: un dato anonimo nato tra l'anteprima e il sì resta sul
    telefono, e la pagina richiede solo per lui). Una transazione:
      1. blocco dell'account contro la cancellazione in corso (account cancellato → 401);
      2. SELECT … FOR UPDATE delle righe con quegli id, tabella per tabella, in ordine fisso
         (Quaderno, misure, stato): nessuno le cambia fino al commit;
      3. ogni id deve essere un dato anonimo di QUESTO dispositivo (per lo stato: alla stessa
         versione dell'anteprima), oppure già di questo account (un «sì» ripetuto);
         altrimenti 409 e niente spostato, nemmeno gli id validi;
      4. UPDATE … WHERE id = ANY(ids) AND chiave_tipo='device' AND chiave=<dispositivo>.
         Stato dei fenomeni: se l'account ha già lo stesso fenomeno resta UNA riga, con l'id
         della riga del telefono (così il «sì» ripetuto la riconosce) e i valori di quella che
         vince (_vince_account); l'altra riga si cancella.
    Idempotente: ripetuto risponde ok con 0. `restanti` = dati anonimi rimasti sul telefono."""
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
    ids = d.get("ids")
    if (not isinstance(ids, list) or not ids or len(ids) > _MAX_IDS
            or not all(isinstance(x, str) and 0 < len(x) <= 64 for x in ids)):
        return jsonify({"errore": "ids mancanti o non validi"}), 400
    parti = _dividi_ids(sorted(set(ids)))
    if parti is None:
        return jsonify({"errore": "ids mancanti o non validi"}), 400
    mio, del_tel = ("user", str(uid)), ("device", dev)
    conn = None; pooled = False
    try:
        conn, pooled = _conn()
        cur = conn.cursor()
        esito = _blocca_identita(cur, "user", str(uid))
        if esito:
            conn.rollback()
            return esito
        # Due «sì» dello stesso account (da due telefoni) in fila, non insieme: senza questo
        # lucchetto entrambi potevano non vedere lo stato dell'altro sull'account e il secondo
        # urtava il vincolo UNIQUE (chiave_tipo, chiave, fenomeno) di stato_fenomeni → 500.
        # Lucchetto di transazione (si scioglie da solo al commit o al rollback), preso PRIMA di
        # ogni riga: ordine fisso, nessun deadlock fra due sì.
        cur.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", ("quaderno-sposta:" + str(uid),))
        esiste = {t: _esiste(cur, t) for t in ("quaderno_record", "misure_banco", "stato_fenomeni")}
        rifiutate = 0
        # 2-3. Quaderno
        q_sposta = []
        if parti["q"]:
            trovate = {}
            if esiste["quaderno_record"]:
                cur.execute("""SELECT id, chiave_tipo, chiave FROM quaderno_record
                               WHERE id = ANY(%s) ORDER BY id FOR UPDATE""", (parti["q"],))
                trovate = {x[0]: (x[1], x[2]) for x in cur.fetchall()}
            for rid in parti["q"]:
                prop = trovate.get(rid)
                if prop == del_tel:
                    q_sposta.append(rid)
                elif prop != mio:
                    rifiutate += 1
        # misure del banco (righe mai modificate: basta l'id)
        m_sposta = []
        if parti["m"]:
            trovate = {}
            if esiste["misure_banco"]:
                cur.execute("""SELECT id, chiave_tipo, chiave FROM misure_banco
                               WHERE id = ANY(%s) ORDER BY id FOR UPDATE""", (parti["m"],))
                trovate = {x[0]: (x[1], x[2]) for x in cur.fetchall()}
            for rid in parti["m"]:
                prop = trovate.get(rid)
                if prop == del_tel:
                    m_sposta.append(rid)
                elif prop != mio:
                    rifiutate += 1
        # stato dei fenomeni (la riga si aggiorna a ogni misura: conta anche la versione)
        s_sposta = []
        if parti["s"]:
            trovate = {}
            if esiste["stato_fenomeni"]:
                cur.execute("SELECT id, chiave_tipo, chiave, fenomeno, stato, quando, " + _VER_STATO +
                            " FROM stato_fenomeni WHERE id = ANY(%s) ORDER BY id FOR UPDATE",
                            (list(parti["s"]),))
                trovate = {x[0]: x for x in cur.fetchall()}
            for rid, ver in sorted(parti["s"].items()):
                r = trovate.get(rid)
                prop = (r[1], r[2]) if r else None
                if prop == del_tel and r[6] == ver:
                    s_sposta.append(r)
                elif prop != mio:
                    rifiutate += 1          # di altri, inesistente, o cambiata dopo l'anteprima
        if rifiutate:
            conn.rollback()
            return jsonify({"ok": False, "codice": "voci_non_valide", "rifiutate": rifiutate,
                            "nota": "alcuni dati non sono (più) anonimi di questo telefono, o sono "
                                    "cambiati dopo l'anteprima: niente spostato"}), 409
        # 4. spostamento
        spostate = spostate_m = spostati_s = 0
        if q_sposta:
            cur.execute("""UPDATE quaderno_record SET chiave_tipo='user', chiave=%s
                           WHERE id = ANY(%s) AND chiave_tipo='device' AND chiave=%s""",
                        (str(uid), q_sposta, dev))
            spostate = max(cur.rowcount or 0, 0)
        if m_sposta:
            cur.execute("""UPDATE misure_banco SET chiave_tipo='user', chiave=%s
                           WHERE id = ANY(%s) AND chiave_tipo='device' AND chiave=%s""",
                        (str(uid), m_sposta, dev))
            spostate_m = max(cur.rowcount or 0, 0)
        if s_sposta:
            cur.execute("""SELECT id, fenomeno, stato, quando FROM stato_fenomeni
                           WHERE chiave_tipo='user' AND chiave=%s AND fenomeno = ANY(%s)
                           ORDER BY id FOR UPDATE""", (str(uid), [r[3] for r in s_sposta]))
            sull_account = {x[1]: x for x in cur.fetchall()}
            for r in s_sposta:
                acc = sull_account.get(r[3])
                if acc is not None:
                    if _vince_account((acc[2], acc[3]), (r[4], r[5])):
                        # resta il contenuto dell'account, nella riga (id) del telefono
                        cur.execute("""UPDATE stato_fenomeni AS t SET stato=a.stato, valore=a.valore,
                                           unita=a.unita, grezzo=a.grezzo, in_finestra=a.in_finestra,
                                           quando=a.quando
                                       FROM stato_fenomeni AS a WHERE t.id=%s AND a.id=%s""", (r[0], acc[0]))
                    cur.execute("DELETE FROM stato_fenomeni WHERE id=%s", (acc[0],))
                cur.execute("""UPDATE stato_fenomeni SET chiave_tipo='user', chiave=%s
                               WHERE id=%s AND chiave_tipo='device' AND chiave=%s""",
                            (str(uid), r[0], dev))
                spostati_s += max(cur.rowcount or 0, 0)
        restanti = 0
        for t, ok in esiste.items():
            if ok:
                cur.execute("SELECT count(*) FROM " + t + " WHERE chiave_tipo='device' AND chiave=%s", (dev,))
                restanti += cur.fetchone()[0]
        conn.commit(); cur.close()
        return jsonify({"ok": True, "spostate": spostate, "spostate_misure": spostate_m,
                        "spostati_stati": spostati_s, "restanti": int(restanti)})
    except Exception as e:
        try:
            if conn: conn.rollback()
        except Exception:
            pass
        if getattr(e, "pgcode", None) in _CONFLITTI:
            # rete di sicurezza: lo stesso account ha scritto lo stesso fenomeno da un'altra parte
            # proprio adesso (fuori dal lucchetto del sì). Tutto annullato, niente perso: si riprova.
            return jsonify({"ok": False, "codice": "riprova",
                            "nota": "un altro dispositivo sta spostando o scrivendo gli stessi dati: "
                                    "niente spostato, riprova"}), 409
        return jsonify({"errore": _testo_errore(e)}), 500
    finally:
        if conn: _chiudi(conn, pooled)
