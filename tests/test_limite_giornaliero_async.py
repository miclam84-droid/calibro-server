"""Tetto giornaliero di /v1/genera-ricetta-async contato anche per IP (rilievo revisore 19/12).

Prima: il tetto (30 generazioni al giorno) contava solo X-Device-Id, che sceglie il client:
cambiandolo a ogni richiesta, lo stesso IP generava senza fine.
Dopo: conta ANCHE per IP del client (utils.ip_client, X-Real-IP dell'edge), in aggiunta al
device; vale il più restrittivo. Il valore (30) non cambia.
Il contatore vero è la tabella gen_cap in Postgres: qui è sostituita da un finto DB in memoria
che esegue la stessa logica (INSERT ... ON CONFLICT ... n = n + 1 RETURNING n). Niente AI, niente
thread, niente rete."""
import flask
import pytest

import routes.api as api

TETTO = 30
IP_VERO = "93.40.1.2"


class _FintoCursore:
    def __init__(self, righe):
        self.righe = righe
        self._ultimo = None

    def execute(self, sql, params=None):
        if "INSERT INTO gen_cap" in sql:
            k = params[0]
            self.righe[k] = self.righe.get(k, 0) + 1
            self._ultimo = (self.righe[k],)

    def fetchone(self):
        return self._ultimo

    def close(self):
        pass


class _FintaConn:
    def __init__(self, righe):
        self.righe = righe

    def cursor(self):
        return _FintoCursore(self.righe)

    def commit(self):
        pass


class _FintoThread:
    def __init__(self, *a, **k):
        pass

    def start(self):
        avviati.append(1)


avviati = []


@pytest.fixture
def ctx(monkeypatch):
    righe = {}
    avviati.clear()
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    monkeypatch.delenv("IP_FONTE", raising=False)
    monkeypatch.setattr(api, "_get_conn", lambda: _FintaConn(righe))
    monkeypatch.setattr(api, "_release_conn", lambda c: None)
    # limite al minuto: altro test. Due nomi perché la PR #791 passa questa rotta da
    # _check_rate_limit_ai a utils.entro_limite_ai_pubblico (così il test regge in entrambi i casi)
    monkeypatch.setattr(api, "_check_rate_limit_ai", lambda *a, **k: True)
    import utils
    monkeypatch.setattr(utils, "entro_limite_ai_pubblico", lambda *a, **k: True)
    monkeypatch.setattr(api, "_ensure_jobs_table", lambda: None)
    monkeypatch.setattr(api, "_pulisci_job_vecchi", lambda: None)
    monkeypatch.setattr(api, "_job_set", lambda *a, **k: None)
    monkeypatch.setattr(api._threading, "Thread", _FintoThread)
    app = flask.Flask(__name__)
    app.register_blueprint(api.bp)
    return {"c": app.test_client(), "righe": righe}


def _genera(c, dev=None, ip=IP_VERO, xff_client=None):
    h = {"X-Real-IP": ip, "X-Forwarded-For": (xff_client + ", " + ip) if xff_client else ip}
    if dev:
        h["X-Device-Id"] = dev
    return c.post("/v1/genera-ricetta-async", json={"richiesta": "un dolce al cioccolato"}, headers=h)


def test_cambiare_device_id_non_aggira_il_tetto_dallo_stesso_ip(ctx):
    for i in range(TETTO):
        assert _genera(ctx["c"], dev=f"dev-{i}").status_code == 202
    r = _genera(ctx["c"], dev="dev-nuovo")
    assert r.status_code == 429
    assert r.get_json()["errore"] == "cap_giornaliero"
    assert len(avviati) == TETTO            # nessuna generazione in più


def test_cambiare_device_e_xff_falsificato_non_aggira_il_tetto(ctx):
    for i in range(TETTO):
        assert _genera(ctx["c"], dev=f"dev-{i}", xff_client=f"10.0.0.{i}").status_code == 202
    assert _genera(ctx["c"], dev="dev-x", xff_client="6.6.6.6").status_code == 429


def test_tetto_per_device_invariato(ctx):
    # stesso device, IP diversi: il tetto per device resta quello di prima
    for i in range(TETTO):
        assert _genera(ctx["c"], dev="dev-fisso", ip=f"93.40.2.{i}").status_code == 202
    r = _genera(ctx["c"], dev="dev-fisso", ip="93.40.3.1")
    assert r.status_code == 429
    assert r.get_json() == {"errore": "cap_giornaliero",
                            "messaggio": "Laboratorio saturo: hai raggiunto il limite di generazioni per oggi. Riprova domani."}


def test_ip_diversi_non_si_bruciano_il_tetto(ctx):
    # utenti diversi (IP e device diversi) non si consumano il tetto a vicenda
    for i in range(TETTO):
        assert _genera(ctx["c"], dev="dev-a", ip="93.40.1.2").status_code == 202
    assert _genera(ctx["c"], dev="dev-b", ip="93.40.9.9").status_code == 202


def test_un_device_non_puo_spacciarsi_per_la_chiave_di_un_ip(ctx):
    # il client sceglie X-Device-Id: non deve poter consumare il conto per IP di un altro
    _genera(ctx["c"], dev="dev-vittima", ip="93.40.5.5")
    chiavi_ip = {k for k in ctx["righe"] if k.startswith("ip:")}
    assert len(chiavi_ip) == 1
    (k_vittima,) = chiavi_ip
    for i in range(TETTO + 2):
        _genera(ctx["c"], dev=k_vittima, ip=f"93.40.6.{i}")
    assert ctx["righe"][k_vittima] == 1
    assert _genera(ctx["c"], dev="dev-vittima-2", ip="93.40.5.5").status_code == 202


def test_l_ip_non_e_salvato_in_chiaro(ctx):
    _genera(ctx["c"], dev="dev-a", ip="93.40.7.7")
    assert not any("93.40.7.7" in k for k in ctx["righe"])


# ── Revisione 19/12 sera: fail-closed ──────────────────────────────────────────────────────
# Prima: se il conteggio su Postgres falliva, _cap_generazioni_ok rispondeva True (fail-open)
# e la generazione AI partiva comunque, senza tetto. Dopo: la generazione è RIFIUTATA (503)
# con un messaggio chiaro, e nel log non finiscono né il device né l'IP.

class _ConnRotta:
    def cursor(self):
        return self

    def execute(self, sql, params=None):
        raise RuntimeError("server closed the connection unexpectedly")

    def close(self):
        pass

    def commit(self):
        pass


def _db_rotto(monkeypatch, modo):
    if modo == "query":
        monkeypatch.setattr(api, "_get_conn", lambda: _ConnRotta())
    else:
        def _nessuna_conn():
            raise RuntimeError("connection pool exhausted")
        monkeypatch.setattr(api, "_get_conn", _nessuna_conn)


@pytest.mark.parametrize("modo", ["query", "connessione"])
def test_db_giu_la_generazione_e_rifiutata(ctx, monkeypatch, modo):
    _db_rotto(monkeypatch, modo)
    r = _genera(ctx["c"], dev="dev-a")
    assert r.status_code == 503
    assert r.get_json() == {"errore": "cap_non_verificabile",
                            "messaggio": "Servizio momentaneamente non disponibile, riprova tra poco."}
    assert avviati == []                     # nessuna generazione AI partita


def test_db_giu_nel_log_niente_dati_personali(ctx, monkeypatch, capsys):
    _db_rotto(monkeypatch, "query")
    _genera(ctx["c"], dev="dev-segreto-123", ip="93.40.8.8")
    out = capsys.readouterr()
    log = out.out + out.err
    assert "GEN-CAP" in log                  # l'errore è registrato...
    assert "dev-segreto-123" not in log      # ...ma senza device
    assert "93.40.8.8" not in log            # ...e senza IP


def test_db_giu_al_secondo_conteggio_rifiuta(ctx, monkeypatch):
    # il conto per device riesce, quello per IP no (errore a metà): si rifiuta lo stesso
    righe = ctx["righe"]

    class _CurMezzo(_FintoCursore):
        def execute(self, sql, params=None):
            if "INSERT INTO gen_cap" in sql and params[0].startswith("ip:"):
                raise RuntimeError("statement timeout")
            return super().execute(sql, params)

    class _ConnMezza(_FintaConn):
        def cursor(self):
            return _CurMezzo(self.righe)

    monkeypatch.setattr(api, "_get_conn", lambda: _ConnMezza(righe))
    r = _genera(ctx["c"], dev="dev-a")
    assert r.status_code == 503
    assert righe == {"dev-a": 1}             # il conto per device è avvenuto
    assert avviati == []


def test_soglie_sono_costanti_modificabili(ctx, monkeypatch):
    # punto D: la soglia per IP è una costante del modulo (nessuna variabile d'ambiente)
    monkeypatch.setattr(api, "_TETTO_GEN_GIORNO_IP", 2)
    assert _genera(ctx["c"], dev="d1").status_code == 202
    assert _genera(ctx["c"], dev="d2").status_code == 202
    assert _genera(ctx["c"], dev="d3").status_code == 429
