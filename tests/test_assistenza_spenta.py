"""Revisore 19/12: il pannello assistenza resta disattivato finché non sono approvate e applicate
le correzioni della promessa di risposta e completate le verifiche di sicurezza.
Di default (variabile ASSISTENZA_PANNELLO_ATTIVO assente) pagina e API rispondono 410,
anche con la chiave admin giusta nell'header; nessuna query, AI o email."""
import pytest

ROTTE = [
    ("GET", "/admin/assistenza"),
    ("GET", "/admin/assistenza/api/elenco"),
    ("GET", "/admin/assistenza/api/utente/123"),
    ("POST", "/admin/assistenza/api/utente/123/genera"),
    ("POST", "/admin/assistenza/api/utente/123/invia"),
]


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "chiave-di-prova")
    monkeypatch.delenv("ASSISTENZA_PANNELLO_ATTIVO", raising=False)
    import routes.admin as adm

    def _vietato(*a, **k):
        raise AssertionError("il pannello spento non deve toccare il database")
    monkeypatch.setattr(adm, "_get_conn", _vietato)
    from app import app
    app.config["TESTING"] = True
    return app.test_client()


@pytest.mark.parametrize("metodo,rotta", ROTTE)
def test_spento_di_default_anche_con_chiave(client, metodo, rotta):
    r = client.open(rotta, method=metodo, headers={"X-Admin-Secret": "chiave-di-prova"}, json={})
    assert r.status_code == 410
    j = r.get_json()
    assert j["disattivato"] is True and j["strumento"] == "assistenza"


@pytest.mark.parametrize("valore", ["", "0", "true", "si"])
def test_solo_il_valore_1_lo_riaccende(client, monkeypatch, valore):
    monkeypatch.setenv("ASSISTENZA_PANNELLO_ATTIVO", valore)
    assert client.get("/admin/assistenza").status_code == 410


def test_con_1_la_pagina_torna(client, monkeypatch):
    monkeypatch.setenv("ASSISTENZA_PANNELLO_ATTIVO", "1")
    assert client.get("/admin/assistenza").status_code == 200
