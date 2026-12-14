"""PR worker a thread (revisore 13/12): sicurezza tra thread del pool e dei limiti di domande."""
import threading, time
import db, utils


class PoolFinto:
    """Si comporta come ThreadedConnectionPool: esaurito per un po', poi libera una connessione."""
    def __init__(self, esaurito_per_s):
        self.fino = time.time() + esaurito_per_s
        self.closeall_chiamato = False
    def getconn(self):
        if time.time() < self.fino:
            raise Exception("connection pool exhausted")
        return ConnFinta()
    def putconn(self, c): pass
    def closeall(self): self.closeall_chiamato = True


class ConnFinta:
    def cursor(self): return CurFinto()
    def commit(self): pass
    def rollback(self): pass


class CurFinto:
    description = None
    def execute(self, *a): pass
    def close(self): pass


def test_pool_occupato_aspetta_e_non_chiude_le_connessioni_altrui(monkeypatch):
    p = PoolFinto(esaurito_per_s=0.5)
    monkeypatch.setattr(db, "_pg_pool", p)
    monkeypatch.setattr(db, "DATABASE_URL", "postgres://finto")
    db._PgCompatPool().execute("UPDATE x SET y=1")          # prima: dopo 0,3 s resettava il pool
    assert p.closeall_chiamato is False
    with db.connessione() as c:                              # stessa attesa sulla porta principale
        assert c is not None


def test_pool_occupato_troppo_a_lungo_da_errore_chiaro(monkeypatch):
    p = PoolFinto(esaurito_per_s=10)
    monkeypatch.setattr(db, "_pg_pool", p)
    monkeypatch.setattr(db, "DATABASE_URL", "postgres://finto")
    t0 = time.time()
    try:
        db._PgCompatPool().execute("SELECT 1")
        assert False, "doveva fallire"
    except RuntimeError as e:
        assert "esaurito" in str(e).lower()
    assert time.time() - t0 < 5
    assert p.closeall_chiamato is False


def test_limite_domande_atomico_con_richieste_simultanee(monkeypatch):
    monkeypatch.setattr(utils, "_rate_store_ai", {})
    limite = utils._RATE_LIMIT_AI
    via = threading.Barrier(40)
    esiti = []
    orig_time = time.time
    def colpo():
        via.wait()
        esiti.append(utils._check_rate_limit_ai("stesso-utente"))
    th = [threading.Thread(target=colpo) for _ in range(40)]
    for t in th: t.start()
    for t in th: t.join()
    assert esiti.count(True) == limite
