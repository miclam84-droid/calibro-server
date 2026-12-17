"""IP del client e limite AI per processo (rilievi del revisore 17/12, PR #778 #779 #782).

Su Railway l'app sta dietro un proxy (l'edge di Railway) che mette X-Real-IP con l'IP del
client e sovrascrive X-Forwarded-For. Un client può comunque spedire X-Forwarded-For a mano:
la parte che scrive lui (a sinistra) non deve mai cambiare l'IP contato.
Il limite AI è contato in memoria, per processo: con N processi gunicorn il limite per
processo è limite // N (minimo 1), così la somma resta entro il limite.
Niente Postgres, niente rete."""
import flask
import pytest

import utils

_app = flask.Flask(__name__)


def _ip(headers=None, remoto="100.64.0.7", proxy=None, monkeypatch=None):
    if monkeypatch is not None:
        if proxy is None:
            monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
        else:
            monkeypatch.setenv("IP_PROXY_FIDATI", str(proxy))
    with _app.test_request_context("/", headers=headers or {},
                                   environ_base={"REMOTE_ADDR": remoto}):
        return utils.ip_client()


# ── IP del client ──

def test_x_real_ip_messo_dal_proxy(monkeypatch):
    assert _ip({"X-Real-IP": "93.40.1.2"}, monkeypatch=monkeypatch) == "93.40.1.2"


def test_x_forwarded_for_falsificato_non_cambia_ip(monkeypatch):
    # il client scrive 6.6.6.6 a sinistra; l'edge mette l'IP vero in X-Real-IP e in coda a XFF
    for falso in ("6.6.6.6", "1.1.1.1, 2.2.2.2", "127.0.0.1"):
        h = {"X-Forwarded-For": falso + ", 93.40.1.2", "X-Real-IP": "93.40.1.2"}
        assert _ip(h, monkeypatch=monkeypatch) == "93.40.1.2"


def test_senza_x_real_ip_conta_solo_l_elemento_del_proxy_fidato(monkeypatch):
    # riserva: X-Forwarded-For, elemento aggiunto dal proxy fidato (da destra), mai il primo
    h = {"X-Forwarded-For": "6.6.6.6, 93.40.1.2"}
    assert _ip(h, monkeypatch=monkeypatch) == "93.40.1.2"
    h = {"X-Forwarded-For": "6.6.6.6, 93.40.1.2, 100.64.0.9"}
    assert _ip(h, proxy=2, monkeypatch=monkeypatch) == "93.40.1.2"


def test_falsificare_x_forwarded_for_non_cambia_la_chiave_contata(monkeypatch):
    ips = {_ip({"X-Forwarded-For": f"10.0.0.{i}, 93.40.1.2", "X-Real-IP": "93.40.1.2"},
               monkeypatch=monkeypatch) for i in range(20)}
    assert ips == {"93.40.1.2"}


def test_senza_header_usa_la_connessione(monkeypatch):
    assert _ip({}, monkeypatch=monkeypatch) == "100.64.0.7"


def test_header_spazzatura_ignorati(monkeypatch):
    h = {"X-Real-IP": "non-un-ip", "X-Forwarded-For": "pippo"}
    assert _ip(h, monkeypatch=monkeypatch) == "100.64.0.7"


def test_x_forwarded_for_piu_corto_dei_proxy_fidati(monkeypatch):
    assert _ip({"X-Forwarded-For": "93.40.1.2"}, proxy=2, monkeypatch=monkeypatch) == "100.64.0.7"


def test_zero_proxy_fidati_ignora_tutti_gli_header(monkeypatch):
    h = {"X-Real-IP": "93.40.1.2", "X-Forwarded-For": "93.40.1.2"}
    assert _ip(h, proxy=0, monkeypatch=monkeypatch) == "100.64.0.7"


def test_valore_di_config_non_valido_torna_al_default(monkeypatch):
    for v in ("", "abc", "-3"):
        monkeypatch.setenv("IP_PROXY_FIDATI", v)
        assert utils._proxy_fidati() == 1


def test_dettaglio_per_la_verifica(monkeypatch):
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    h = {"X-Forwarded-For": "6.6.6.6, 93.40.1.2", "X-Real-IP": "93.40.1.2"}
    with _app.test_request_context("/", headers=h, environ_base={"REMOTE_ADDR": "100.64.0.7"}):
        d = utils.ip_client_dettaglio()
    assert d == {"ip": "93.40.1.2", "fonte": "x-real-ip", "elementi_x_forwarded_for": 2,
                 "x_real_ip_presente": True, "proxy_fidati": 1}


# ── limite per processo ──

def test_worker_letti_da_gunicorn_conf():
    assert utils._worker_da_config("workers = 2\nthreads = 8\n", {}) == 2
    # gunicorn: il file prevale su WEB_CONCURRENCY
    assert utils._worker_da_config("workers = 3\n", {"WEB_CONCURRENCY": "7"}) == 3
    # vale l'ultima assegnazione, come in Python
    assert utils._worker_da_config("workers = 2\nworkers = 4\n", {}) == 4


def test_worker_da_web_concurrency_se_il_file_non_li_fissa():
    assert utils._worker_da_config("threads = 8\n", {"WEB_CONCURRENCY": "4"}) == 4
    assert utils._worker_da_config(None, {"WEB_CONCURRENCY": "4"}) == 4
    assert utils._worker_da_config("workers = int(x)\n", {"WEB_CONCURRENCY": "3"}) == 3
    assert utils._worker_da_config(None, {}) == 1
    assert utils._worker_da_config("non è python (", {"WEB_CONCURRENCY": "boh"}) == 1


def test_config_vera_del_repository():
    # gunicorn.conf.py del repo: workers = 2
    assert utils._worker_gunicorn() == 2
    assert utils.limite_ai_per_processo() == 5


@pytest.mark.parametrize("worker,atteso", [(1, 10), (2, 5), (3, 3), (4, 2), (10, 1), (16, 1)])
def test_limite_per_processo_somma_entro_il_limite(monkeypatch, worker, atteso):
    monkeypatch.setattr(utils, "_worker_gunicorn", lambda: worker)
    lim = utils.limite_ai_per_processo()
    assert lim == atteso
    if worker <= utils._RATE_LIMIT_AI:
        assert lim * worker <= utils._RATE_LIMIT_AI


def test_entro_limite_ai_pubblico_usa_ip_affidabile_e_limite_per_processo(monkeypatch):
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    monkeypatch.setattr(utils, "_rate_store_ai", {})
    monkeypatch.setattr(utils, "_worker_gunicorn", lambda: 2)
    esiti = []
    for i in range(7):
        h = {"X-Forwarded-For": f"10.9.9.{i}, 93.40.1.2", "X-Real-IP": "93.40.1.2",
             "X-Device-Id": f"dev-{i}"}
        with _app.test_request_context("/", method="POST", headers=h):
            esiti.append(utils.entro_limite_ai_pubblico("prova:"))
    assert esiti == [True] * 5 + [False] * 2


# ── fonte configurabile e IPv6 (aggiunte 17/12) ──

def test_ip_fonte_x_forwarded_for_ignora_x_real_ip(monkeypatch):
    # via di riserva se la verifica in produzione mostrasse X-Real-IP falsificabile
    monkeypatch.setenv("IP_FONTE", "x-forwarded-for")
    h = {"X-Real-IP": "198.51.100.9", "X-Forwarded-For": "6.6.6.6, 93.40.1.2"}
    assert _ip(h, monkeypatch=monkeypatch) == "93.40.1.2"
    monkeypatch.setenv("IP_FONTE", "valore-strano")       # non valido: default x-real-ip
    assert _ip(h, monkeypatch=monkeypatch) == "198.51.100.9"


def test_ipv6_stessa_rete_64_stesso_conto(monkeypatch):
    # chi ha una rete IPv6 /64 ha miliardi di indirizzi: il conto e' per rete /64
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    monkeypatch.setattr(utils, "_rate_store_ai", {})
    monkeypatch.setattr(utils, "_worker_gunicorn", lambda: 2)
    esiti = []
    for i in range(7):
        h = {"X-Real-IP": "2a01:db8:1:2::%x" % (i + 1)}
        with _app.test_request_context("/", method="POST", headers=h):
            esiti.append(utils.entro_limite_ai_pubblico("prova:"))
    assert esiti == [True] * 5 + [False] * 2
    # un'altra rete /64 ha il suo conto
    with _app.test_request_context("/", method="POST", headers={"X-Real-IP": "2a01:db8:1:3::1"}):
        assert utils.entro_limite_ai_pubblico("prova:") is True
