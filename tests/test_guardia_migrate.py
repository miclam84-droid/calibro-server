"""Guardia di migrate_postgres.py (G4 / R-MIGRATE, approvata dal revisore il 16/12).
Lo script fa TRUNCATE di nodes ed edges e prima chiude tutte le connessioni:
contro la produzione cancellerebbe i nodi che i seed non ricostruiscono.
Qui si verifica, con una connessione finta, che rifiuti PRIMA di scrivere o
di chiudere connessioni."""
import pytest

import migrate_postgres as mp


class _Cur:
    def __init__(self, log, sospese, ha_nodes, n_nodes):
        self.log, self.sospese, self.ha_nodes, self.n = log, sospese, ha_nodes, n_nodes
        self._r = None

    def execute(self, sql, *a):
        self.log.append(sql)
        if "to_regclass" in sql:
            self._r = (self.sospese, self.ha_nodes)
        elif "count(*) FROM nodes" in sql:
            self._r = (self.n,)
        else:
            self._r = None

    def fetchone(self):
        return self._r

    def fetchall(self):
        return []

    def close(self):
        pass


class _Conn:
    def __init__(self, log, **kw):
        self.log, self.kw = log, kw
        self.autocommit = False

    def set_session(self, **kw):
        self.log.append(f"set_session {sorted(kw.items())}")

    def cursor(self):
        return _Cur(self.log, **self.kw)

    def commit(self):
        self.log.append("COMMIT")

    def rollback(self):
        pass

    def close(self):
        pass


def _prepara(monkeypatch, sospese=False, ha_nodes=True, n_nodes=0, env=None):
    log = []
    monkeypatch.setattr(mp.psycopg2, "connect",
                        lambda url: _Conn(log, sospese=sospese, ha_nodes=ha_nodes, n_nodes=n_nodes))
    for v in ("RAILWAY_ENVIRONMENT_NAME", "RAILWAY_ENVIRONMENT", "RAILWAY_PROJECT_ID",
              "MATTER_MIGRATE_DB_DI_PROVA"):
        monkeypatch.delenv(v, raising=False)
    for k, v in (env or {}).items():
        monkeypatch.setenv(k, v)
    monkeypatch.setenv("DATABASE_URL", "postgresql://finto/finto")
    return log


def _pericolose(log):
    return [q for q in log if "pg_terminate_backend" in q or "TRUNCATE" in q
            or q.strip().upper().startswith(("INSERT", "UPDATE", "DELETE", "ALTER", "CREATE"))]


def test_produzione_riconosciuta_da_conoscenze_sospese(monkeypatch):
    log = _prepara(monkeypatch, sospese=True, n_nodes=7418,
                   env={"MATTER_MIGRATE_DB_DI_PROVA": "si"})
    with pytest.raises(SystemExit) as e:
        mp.main()
    assert e.value.code == 2
    assert _pericolose(log) == []          # nessuna connessione chiusa, nessuna scrittura


def test_dentro_railway_non_parte_nemmeno_su_db_vuoto(monkeypatch):
    log = _prepara(monkeypatch, n_nodes=0, env={"RAILWAY_ENVIRONMENT_NAME": "production"})
    with pytest.raises(SystemExit) as e:
        mp.main()
    assert e.value.code == 2
    assert log == []                       # non si collega neppure


def test_db_con_nodi_richiede_conferma_esplicita(monkeypatch):
    log = _prepara(monkeypatch, n_nodes=3026)
    with pytest.raises(SystemExit) as e:
        mp.main()
    assert e.value.code == 2
    assert _pericolose(log) == []


def test_la_guardia_legge_soltanto(monkeypatch):
    log = _prepara(monkeypatch, n_nodes=0)
    assert mp._guardia("postgresql://finto/finto") is None
    assert any("readonly" in q for q in log)
    assert _pericolose(log) == []


def test_db_di_prova_dichiarato_passa(monkeypatch):
    _prepara(monkeypatch, n_nodes=3026, env={"MATTER_MIGRATE_DB_DI_PROVA": "si"})
    assert mp._guardia("postgresql://finto/finto") is None
