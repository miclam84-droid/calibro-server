"""/admin/ip-client: verifica in produzione di come l'app legge l'IP dietro l'edge di Railway
(rilievo del revisore 17/12). Solo lettura: restituisce l'IP calcolato e pochi conteggi,
non scrive nel DB, non stampa nei log, non salva nulla. Segreto SOLO nell'header
X-Admin-Secret (mai nell'URL). Niente Postgres, niente rete."""
import flask
import pytest

import oss
import routes.admin as admin

SEGRETO = "segreto-di-prova-1234567890"


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", SEGRETO)
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    toccati = []

    def vietato(*a, **k):
        toccati.append(a)
        raise AssertionError("questo endpoint non deve toccare DB o log")

    monkeypatch.setattr(admin, "_get_conn", vietato)
    monkeypatch.setattr(oss, "log_write", vietato)
    app = flask.Flask(__name__)
    app.register_blueprint(admin.bp)
    c = app.test_client()
    c.toccati = toccati
    return c


def _h(**extra):
    h = {"X-Real-IP": "93.40.1.2", "X-Forwarded-For": "6.6.6.6, 93.40.1.2"}
    h.update(extra)
    return h


def test_senza_segreto_403_e_nessun_dato(client):
    r = client.get("/admin/ip-client", headers=_h())
    assert r.status_code == 403
    assert b"93.40.1.2" not in r.data


def test_segreto_nell_url_non_basta(client):
    r = client.get("/admin/ip-client?s=" + SEGRETO, headers=_h())
    assert r.status_code == 403


def test_segreto_sbagliato_403(client):
    assert client.get("/admin/ip-client", headers=_h(**{"X-Admin-Secret": "no"})).status_code == 403


def test_risponde_solo_ip_calcolato_e_conteggi(client, capsys):
    r = client.get("/admin/ip-client", headers=_h(**{"X-Admin-Secret": SEGRETO}))
    assert r.status_code == 200
    assert r.get_json() == {"ip_calcolato": "93.40.1.2", "fonte": "x-real-ip",
                            "elementi_x_forwarded_for": 2, "x_real_ip_presente": True,
                            "proxy_fidati": 1}
    assert "no-store" in r.headers.get("Cache-Control", "")
    assert b"6.6.6.6" not in r.data          # il valore inventato dal client non viene ripetuto
    assert capsys.readouterr().out == ""     # nulla nei log
    assert client.toccati == []              # nessun DB, nessun log OSS


def test_x_forwarded_for_falsificato_non_cambia_ip_calcolato(client):
    for falso in ("1.1.1.1", "127.0.0.1, 10.0.0.1"):
        h = _h(**{"X-Admin-Secret": SEGRETO, "X-Forwarded-For": falso + ", 93.40.1.2"})
        assert client.get("/admin/ip-client", headers=h).get_json()["ip_calcolato"] == "93.40.1.2"


def test_solo_get(client):
    r = client.post("/admin/ip-client", headers=_h(**{"X-Admin-Secret": SEGRETO}))
    assert r.status_code == 405
