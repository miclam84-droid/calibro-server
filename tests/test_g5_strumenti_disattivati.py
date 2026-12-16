"""G5 (controllo 16/12): i cinque strumenti di costruzione sono spenti in modo
esplicito. Con la chiave admin rispondono 410 «disattivato», senza toccare il
database e senza chiamare l'AI; senza chiave restano 403 come prima."""
import urllib.request

import flask
import pytest

import routes.admin as admin

STRUMENTI = [
    ("POST", "/admin/build-cron", "build-cron"),
    ("GET", "/admin/build-cron", "build-cron"),
    ("POST", "/admin/build-continuo", "build-continuo"),
    ("POST", "/admin/build-batch", "build-batch"),
    ("GET", "/admin/build-status", "build-status"),
]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "segreto-test")

    def vietato(*a, **k):
        raise AssertionError("uno strumento disattivato non deve toccare DB, rete o AI")

    monkeypatch.setattr(admin, "_get_conn", vietato)
    monkeypatch.setattr(admin, "_init_account_tables", vietato)
    monkeypatch.setattr(admin, "carica_grafo", vietato)
    monkeypatch.setattr(urllib.request, "urlopen", vietato)
    app = flask.Flask(__name__)
    app.register_blueprint(admin.bp)
    return app.test_client()


@pytest.mark.parametrize("metodo,url,nome", STRUMENTI)
def test_disattivato_con_chiave(client, metodo, url, nome):
    r = client.open(url, method=metodo, headers={"X-Admin-Secret": "segreto-test"}, json={})
    assert r.status_code == 410
    d = r.get_json()
    assert d["disattivato"] is True and d["strumento"] == nome


@pytest.mark.parametrize("metodo,url,nome", STRUMENTI)
def test_senza_chiave_resta_403(client, metodo, url, nome):
    r = client.open(url, method=metodo, json={})
    assert r.status_code == 403


def test_admin_init_disattivato(client):
    r = client.post("/v1/admin/init", json={"secret": "segreto-test"})
    assert r.status_code == 410
    assert r.get_json()["strumento"] == "admin-init"
    assert client.post("/v1/admin/init", json={"secret": "sbagliato"}).status_code == 403
