# ============================================================
# db.py — layer dati: compatibilita Postgres/SQLite, connection pool,
# caricamento grafo, helper _dati.
# ============================================================
import sqlite3
import json
import contextlib
import threading
import time as _time_db

from config import DATABASE_URL, GRAFO


class _PgRow(dict):
    """Riga Postgres accessibile come dizionario."""
    pass


class _PgCompat:
    """Avvolge una connessione Postgres per farla sembrare sqlite3."""

    def __init__(self, conn):
        self._conn = conn

    def execute(self, sql, params=()):
        cur = self._conn.cursor()
        cur.execute(sql.replace("?", "%s"), params)
        if cur.description:
            cols = [d[0] for d in cur.description]
            rows = [_PgRow(zip(cols, r)) for r in cur.fetchall()]
            return _PgCursorResult(rows)
        self._conn.commit()
        return _PgCursorResult([])


class _PgCursorResult:
    def __init__(self, rows):
        self._rows = rows

    def fetchall(self):
        return self._rows

    def fetchone(self):
        return self._rows[0] if self._rows else None

    def __iter__(self):
        return iter(self._rows)


_pg_conn = None
_pg_pool = None


class _PgCompatPool:
    """Versione thread-safe di _PgCompat.
    Ogni execute() prende una connessione dal pool, esegue, e la rilascia
    nel finally. Nessuna connessione globale — safe per richieste concorrenti.
    Le route usano db.execute() identico a prima — zero modifiche."""

    def execute(self, sql, params=()):
        p = _get_pool()
        if not p:
            raise RuntimeError("Pool Postgres non disponibile")
        conn = None
        import time as _time
        # PR worker a thread (revisore 13/12): se le connessioni sono solo TUTTE IN USO da altre
        # richieste, si aspetta che se ne liberi una (fino a ~3 s). Il reset del pool chiuderebbe
        # anche le connessioni che le altre richieste stanno usando: resta solo per i guasti veri.
        _attesa = 0.0
        while True:
            try:
                conn = p.getconn()
                break
            except Exception as _e:
                if not _pool_esaurito(_e) or _attesa >= 3.0:
                    break
                _time_db.sleep(0.05); _attesa += 0.05
        for attempt in range(3):
            if conn is not None:
                break
            try:
                conn = p.getconn()
                break
            except Exception as _e:
                if _pool_esaurito(_e):
                    raise RuntimeError("Pool esaurito — riprova tra un momento")
                if attempt < 2:
                    _time.sleep(0.1 * (attempt + 1))
                    # al secondo tentativo resetta il pool
                    if attempt == 1:
                        p = _reset_pool()
                        if not p:
                            raise RuntimeError("Pool non disponibile dopo reset")
                else:
                    raise RuntimeError("Pool esaurito — riprova tra un momento")
        try:
            cur = conn.cursor()
            cur.execute(sql.replace("?", "%s"), params)
            if cur.description:
                cols = [d[0] for d in cur.description]
                rows = [_PgRow(zip(cols, r)) for r in cur.fetchall()]
                cur.close()
                return _PgCursorResult(rows)
            conn.commit()
            cur.close()
            return _PgCursorResult([])
        except Exception:
            if conn:
                try:
                    conn.rollback()
                except Exception:
                    pass
            raise
        finally:
            if conn:
                try:
                    p.putconn(conn)
                except Exception:
                    pass

# PR worker a thread (revisore 13/12): due richieste arrivate nello stesso istante non devono
# creare due pool (il secondo resterebbe aperto per sempre). Il pool resta di 10 connessioni
# per processo, come prima: i thread non aumentano le connessioni al database.
_POOL_LOCK = threading.Lock()

def _get_pool():
    global _pg_pool
    if _pg_pool is None and DATABASE_URL:
        with _POOL_LOCK:
            if _pg_pool is None:
                from psycopg2 import pool as _pgpool
                _pg_pool = _pgpool.ThreadedConnectionPool(2, 10, DATABASE_URL)
    return _pg_pool

def _reset_pool():
    """Distrugge e ricrea il pool — chiamato quando tutte le connessioni sono morte."""
    global _pg_pool
    with _POOL_LOCK:
        try:
            if _pg_pool:
                _pg_pool.closeall()
        except Exception:
            pass
        _pg_pool = None
    return _get_pool()


def _pool_esaurito(e):
    """True se getconn() ha fallito solo perché tutte le connessioni sono in uso (non perché sono morte)."""
    return "exhausted" in str(e).lower()

def _get_conn():
    """Prende una connessione dal pool.
    Solleva RuntimeError se il pool è esaurito — così i try/except esistenti
    nelle route catturano l'errore invece di crashare con AttributeError su None."""
    p = _get_pool()
    if p:
        _attesa = 0.0
        while True:
            try:
                conn = p.getconn()
                if conn is None:
                    raise RuntimeError("Pool esaurito")
                # Verifica finale #790 (19/12): chi accende autocommit su una connessione del pool non
                # lo rispegne (es. /v1/composti nel ramo d'errore) e il pool non lo azzera. In autocommit
                # i lucchetti (auth.blocca_account, FOR UPDATE della cancellazione) durano UNA istruzione.
                if getattr(conn, "autocommit", False):
                    conn.autocommit = False
                return conn
            except RuntimeError:
                raise
            except Exception as e:
                # PR worker a thread: connessioni tutte in uso → aspetta che se ne liberi una (~3 s)
                if _pool_esaurito(e) and _attesa < 3.0:
                    _time_db.sleep(0.05); _attesa += 0.05
                    continue
                raise RuntimeError(f"Pool non disponibile: {e}") from e
    raise RuntimeError("Database non configurato")

def _release_conn(conn):
    """Rilascia la connessione al pool."""
    p = _get_pool()
    if p and conn:
        try:
            p.putconn(conn)
        except Exception:
            pass


@contextlib.contextmanager
def connessione():
    """La porta UNICA per una connessione dal pool.

    Uso:
        with connessione() as conn:
            cur = conn.cursor()
            cur.execute(...)
            conn.commit()      # per le scritture

    Garantisce che la connessione torni SEMPRE nel pool, anche se dentro
    il blocco scoppia un'eccezione — elimina i leak del pattern
    'connect ... close() solo sul percorso buono'. Da preferire a
    psycopg2.connect() grezzo (che salta il pool e non è limitato).
    """
    conn = _get_conn()
    try:
        yield conn
    finally:
        # lascia la connessione pulita per il prossimo nel pool:
        # scarta eventuale transazione non committata (le scritture committano
        # esplicitamente dentro il blocco; qui è un no-op dopo un commit).
        try:
            conn.rollback()
        except Exception:
            pass
        _release_conn(conn)


def _connetti_postgres():
    global _pg_conn
    import psycopg2
    if _pg_conn is None or _pg_conn.closed:
        _pg_conn = psycopg2.connect(DATABASE_URL)
    return _PgCompat(_pg_conn)


def carica_grafo():
    """Restituisce un oggetto db compatibile con sqlite3.
    Su Postgres: _PgCompatPool — thread-safe, ogni execute prende e rilascia
    una connessione dal pool. Zero connessioni globali.
    In locale: sqlite3 in memoria dai seed."""
    if DATABASE_URL:
        return _PgCompatPool()
    db = sqlite3.connect(":memory:")
    db.row_factory = sqlite3.Row
    try:
        schema = (GRAFO/"schema.sql").read_text(encoding="utf-8").replace("JSONB","TEXT")
        db.executescript(schema)
        for s in sorted(GRAFO.glob("seed-*.sql")):
            try:
                db.executescript(s.read_text(encoding="utf-8"))
            except sqlite3.OperationalError:
                pass  # seed con caratteri speciali — skip in locale
    except Exception:
        pass
    return db


def _dati(campo):
    if campo is None:
        return {}
    if isinstance(campo, dict):
        return campo
    return json.loads(campo or "{}")


# DDL unico e idempotente per worker_log.
# Riserva del revisore 25/12 (#839): tutte le scritture in worker_log passano da
# scrivi_worker_log, che applica la stessa ripulitura di errori_interni (email, token,
# chiavi, password, valori dei DETAIL di Postgres) prima dell'INSERT.
_WORKER_LOG_DDL = (
    "CREATE TABLE IF NOT EXISTS worker_log "
    "(id SERIAL PRIMARY KEY, ts TIMESTAMP DEFAULT NOW(), testo TEXT)"
)


def assicura_worker_log(cur):
    """Crea la tabella worker_log se non esiste (idempotente).

    Prende un cursor psycopg2 GIÀ APERTO ed esegue il DDL. NON committa:
    il commit resta responsabilità del chiamante, esattamente come nei
    siti attuali (che chiamano cur.execute(...) dentro una transazione
    e committano più avanti). Non apre connessioni né tocca il pool.

    Schema identico a quello già in uso in produzione:
        worker_log(id SERIAL PRIMARY KEY, ts TIMESTAMP DEFAULT NOW(), testo TEXT)

    Cablaggio fatto (revisore 25/12): i siti chiamanti usano scrivi_worker_log(cur, testo),
    che chiama questa funzione e poi scrive il testo ripulito.
    """
    cur.execute(_WORKER_LOG_DDL)


def scrivi_worker_log(cur, testo):
    """Unica scrittura in worker_log (revisore 25/12, riserva su #839).

    Crea la tabella se manca (assicura_worker_log) e inserisce il testo DOPO la ripulitura
    di errori_interni.ripulisci: niente email, token, chiavi, password o valori dei DETAIL di
    Postgres. NON committa (come prima: il commit resta al chiamante). I rami d'errore dei
    worker passano già un testo generico col codice di riferimento (testo_errore), il
    dettaglio va solo nel log del server; questa ripulitura è la rete sotto, per quello che
    arriva da fuori (risposte di servizi esterni, nomi, messaggi composti a mano)."""
    from errori_interni import ripulisci
    assicura_worker_log(cur)
    cur.execute("INSERT INTO worker_log (testo) VALUES (%s)",
                (ripulisci("" if testo is None else testo, 100_000),))   # nessun taglio nuovo
