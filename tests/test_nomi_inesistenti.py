"""Corsia veloce 16/12: nomi usati ma mai definiti (ruff F821) in codice che oggi non viene raggiunto.
Prima della correzione chiamarli dava NameError; il comportamento reale per gli utenti non cambia."""
import importlib


def test_stima_costo_categoria_con_nome_non_cade():
    cu = importlib.import_module("cifra_utils")
    # prima: NameError su _PREZZI_ISMEA appena si passava `nome`
    assert cu._stima_costo_categoria("vino", nome="Barolo") == cu._stima_costo_categoria("vino")


def test_aggiorna_profilo_senza_database_non_cade(monkeypatch):
    monkeypatch.delenv("DATABASE_URL", raising=False)
    import config
    monkeypatch.setattr(config, "DATABASE_URL", None)
    u = importlib.import_module("utils")
    profilo = u._profilo_default()
    # prima: NameError su DATABASE_URL
    assert u._aggiorna_profilo(profilo, "limone", "zucchero", 1, "bar") == profilo


def test_abbina_batch_rimossa():
    # funzione senza indirizzo che chiamava abbina(), rimossa nella Pulizia 3a (7c216a2)
    src = open("app.py", encoding="utf-8").read()
    assert "def abbina_batch" not in src
