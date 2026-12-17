"""Limite di frequenza su /v1/supporto (pagine pubbliche, approvato dal revisore 17/12).
Riusa utils._check_rate_limit_ai con budget separato, per IP e per X-Device-Id.
Correzioni 17/12: IP letto solo dal proxy fidato (utils.ip_client) e limite per processo
(10 // processi gunicorn: con 2 processi 5 per processo, al massimo 10 in tutto).
Oltre il limite: 429 chiaro e NESSUNA chiamata AI, DB o email. Nessun Postgres."""
import flask
import pytest

import routes.misc as misc
import utils

LIMITE = 5   # per processo: 10 // 2 processi gunicorn (fissati a 2 nella fixture)


@pytest.fixture
def ctx(monkeypatch):
    stato = {"ai": 0, "email": 0, "db": 0}

    def ai(*a, **k):
        stato["ai"] += 1
        return "ok"

    def db(*a, **k):
        stato["db"] += 1
        raise RuntimeError("nessun DB nei test")

    monkeypatch.setattr(utils, "_rate_store_ai", {})
    monkeypatch.setattr(utils, "_worker_gunicorn", lambda: 2, raising=False)
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    monkeypatch.setattr(misc, "DATABASE_URL", None)
    monkeypatch.setattr(misc, "_get_conn", db)
    monkeypatch.setattr(misc, "_utente_da_token", lambda tok: None)
    monkeypatch.setattr(misc, "_haiku_raw", ai)
    monkeypatch.setattr(misc, "_invia_email_resend", lambda **k: stato.__setitem__("email", stato["email"] + 1))
    app = flask.Flask(__name__)
    app.register_blueprint(misc.bp)
    stato["client"] = app.test_client()
    return stato


def _invia(c, ip="1.2.3.4", dev=None, xff_client=None):
    # come arriva dall'edge di Railway: X-Real-IP = IP vero; in X-Forwarded-For l'edge mette
    # l'IP vero in fondo; xff_client = quello che il client scrive a mano a sinistra
    h = {"X-Real-IP": ip, "X-Forwarded-For": (xff_client + ", " + ip) if xff_client else ip}
    if dev:
        h["X-Device-Id"] = dev
    return c.post("/v1/supporto", json={"testo": "aiuto"}, headers=h)


def test_oltre_il_limite_429_senza_ai(ctx):
    for _ in range(LIMITE):
        assert _invia(ctx["client"]).status_code == 200
    assert ctx["ai"] == LIMITE
    r = _invia(ctx["client"])
    assert r.status_code == 429
    d = r.get_json()
    assert d["errore"] == "troppe_richieste" and "Aspetta" in d["messaggio"]
    assert ctx["ai"] == LIMITE          # nessuna chiamata AI in più
    assert ctx["email"] == LIMITE       # nessuna email in più


def test_cambiare_device_id_non_aggira_il_limite_per_ip(ctx):
    for i in range(LIMITE):
        assert _invia(ctx["client"], dev=f"dev-{i}").status_code == 200
    assert _invia(ctx["client"], dev="dev-nuovo").status_code == 429
    assert ctx["ai"] == LIMITE


def test_cambiare_ip_non_aggira_il_limite_per_device(ctx):
    for i in range(LIMITE):
        assert _invia(ctx["client"], ip=f"10.0.0.{i}", dev="stesso").status_code == 200
    assert _invia(ctx["client"], ip="10.0.1.1", dev="stesso").status_code == 429
    assert ctx["ai"] == LIMITE


def test_budget_separato_da_chiedi(ctx):
    for _ in range(LIMITE):
        _invia(ctx["client"], dev="d1")
    assert _invia(ctx["client"], dev="d1").status_code == 429
    # il budget di /chiedi (chiavi "dev:..." / "ip:...") non è stato consumato dal supporto
    assert utils._check_rate_limit_ai("dev:d1") is True
    assert utils._check_rate_limit_ai("ip:1.2.3.4") is True


def test_altro_utente_non_bloccato(ctx):
    for _ in range(LIMITE + 2):
        _invia(ctx["client"], ip="1.1.1.1", dev="a")
    assert _invia(ctx["client"], ip="2.2.2.2", dev="b").status_code == 200


def test_x_forwarded_for_falsificato_non_aggira_il_limite(ctx):
    # stesso client (stesso IP vero), ogni richiesta con un X-Forwarded-For inventato diverso
    for i in range(LIMITE):
        assert _invia(ctx["client"], xff_client=f"10.9.9.{i}").status_code == 200
    r = _invia(ctx["client"], xff_client="10.9.9.250")
    assert r.status_code == 429
    assert ctx["ai"] == LIMITE


def test_limite_per_processo_con_due_processi(ctx):
    # 2 processi gunicorn: 5 per processo, cosi' in tutto non si superano 10 al minuto
    for _ in range(5):
        assert _invia(ctx["client"], dev="d").status_code == 200
    assert _invia(ctx["client"], dev="d").status_code == 429
    assert ctx["ai"] == 5
