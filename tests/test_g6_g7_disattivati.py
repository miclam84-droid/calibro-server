"""G6 e G7 (controllo 16/12, approvati dal revisore): ricerca foto ricette e
traduzione continua delle ricette spenti in modo esplicito: 410 con chiave,
403 senza, nessun accesso a DB, rete, AI o thread."""
import threading
import urllib.request

import flask
import pytest

import routes.admin as admin

STRUMENTI = [("/admin/cerca-foto-ricette", "cerca-foto-ricette"),
             ("/admin/traduci-continuo", "traduci-continuo")]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "segreto-test")

    def vietato(*a, **k):
        raise AssertionError("uno strumento disattivato non deve toccare DB, rete, AI o thread")

    monkeypatch.setattr(admin, "_get_conn", vietato)
    monkeypatch.setattr(urllib.request, "urlopen", vietato)
    monkeypatch.setattr(threading.Thread, "start", vietato)
    app = flask.Flask(__name__)
    app.register_blueprint(admin.bp)
    return app.test_client()


@pytest.mark.parametrize("url,nome", STRUMENTI)
def test_disattivato_con_chiave(client, url, nome):
    r = client.get(url, headers={"X-Admin-Secret": "segreto-test"})
    assert r.status_code == 410
    d = r.get_json()
    assert d["disattivato"] is True and d["strumento"] == nome


@pytest.mark.parametrize("url,nome", STRUMENTI)
def test_senza_chiave_resta_403(client, url, nome):
    assert client.get(url).status_code == 403
