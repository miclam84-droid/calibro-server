"""Isolamento tra test: il limitatore AI tiene i conteggi in memoria (utils._rate_store_ai).
Senza azzerarlo, i test che chiamano /v1/supporto o altre rotte AI consumano lo stesso
budget per IP e falliscono a seconda dell'ordine di esecuzione (visto unendo questa PR con #781)."""
import pytest


@pytest.fixture(autouse=True)
def _azzera_limitatore_ai(monkeypatch):
    import utils
    if hasattr(utils, "_rate_store_ai"):
        monkeypatch.setattr(utils, "_rate_store_ai", {})
    if hasattr(utils, "_rate_store_login_email"):    # limite dei login sbagliati per email (in memoria)
        monkeypatch.setattr(utils, "_rate_store_login_email", {})
    yield
