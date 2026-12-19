"""IP fidato su chat, accesso e reset password (rilievo del revisore 19/12).

Prima: /chiedi, /chiedi/stream, _chiave_rate (senza X-Device-Id), registrazione, login e
richiesta di reset password contavano il PRIMO elemento di X-Forwarded-For, che il client
scrive a mano. Bastava cambiarlo a ogni richiesta per avere una chiave nuova a ogni richiesta.
Dopo: tutte leggono utils.ip_client() (X-Real-IP messo dall'edge di Railway; riserva:
X-Forwarded-For contato da destra con IP_PROXY_FIDATI).
Le richieste arrivano come dall'edge: X-Real-IP = IP vero; X-Forwarded-For = parte scritta
dal client a sinistra + IP vero in fondo. I limiti e i messaggi NON cambiano: qui si
controlla solo QUALE chiave viene contata. Niente Postgres, niente AI, niente rete."""
import flask
import pytest

import routes.auth_routes as auth_routes
import routes.chat as chat
import utils

IP_VERO = "93.40.1.2"
FALSI = ["6.6.6.6", "1.1.1.1, 2.2.2.2", "127.0.0.1", "10.0.0.9"]


def _h(falso=None, dev=None, ip=IP_VERO):
    h = {"X-Real-IP": ip, "X-Forwarded-For": (falso + ", " + ip) if falso else ip}
    if dev:
        h["X-Device-Id"] = dev
    return h


@pytest.fixture
def ctx(monkeypatch):
    """Spie sui contatori: registrano la chiave e bloccano (429) prima di qualunque lavoro."""
    st = {"ip": [], "ai": [], "gate": []}
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    monkeypatch.delenv("IP_FONTE", raising=False)

    def spia_ip(blocca):
        def f(chiave):
            st["ip"].append(chiave)
            return not blocca
        return f

    def spia_ai(blocca):
        def f(chiave, *a, **k):
            st["ai"].append(chiave)
            return not blocca
        return f

    st["spia_ip"], st["spia_ai"] = spia_ip, spia_ai
    # /chiedi: limite IP passa, limite AI blocca -> 429 con le due chiavi registrate
    monkeypatch.setattr(chat, "_check_rate_limit", spia_ip(False))
    monkeypatch.setattr(chat, "_check_rate_limit_ai", spia_ai(True))
    # accesso/registrazione/reset: il limite IP blocca subito -> 429, nessun DB
    monkeypatch.setattr(auth_routes, "_check_rate_limit", spia_ip(True))
    app = flask.Flask(__name__)
    app.register_blueprint(chat.bp)
    app.register_blueprint(auth_routes.bp)
    st["c"] = app.test_client()
    return st


def _stream_ctx(monkeypatch, st):
    # /chiedi/stream: limite AI passa, guida spenta, gate trial registra l'IP e blocca (402)
    monkeypatch.setattr(chat, "_check_rate_limit_ai", st["spia_ai"](False))
    monkeypatch.setattr(chat, "_guida_risposta", lambda d, l: (None, None))

    def gate(tok, dev, ip):
        st["gate"].append(ip)
        return {"errore": "trial_esaurito"}, 402, {}
    monkeypatch.setattr(chat, "_gate_trial_chat", gate)


# ── /chiedi (la chat principale) ──

def test_chiedi_xff_falsificato_non_cambia_le_chiavi(ctx):
    for f in FALSI:
        r = ctx["c"].post("/chiedi", json={"domanda": "perché la maionese impazzisce"}, headers=_h(f))
        assert r.status_code == 429
    assert set(ctx["ip"]) == {IP_VERO}              # limite per IP
    assert set(ctx["ai"]) == {"ip:" + IP_VERO}      # limite AI (_chiave_rate senza device)


def test_chiedi_caso_normale_invariato(ctx):
    r = ctx["c"].post("/chiedi", json={"domanda": "x"}, headers=_h(dev="dev-123"))
    assert r.status_code == 429
    assert r.get_json() == {"errore": "rate_limit",
                            "messaggio": "Troppe domande in poco tempo. Attendi un minuto."}
    assert ctx["ip"] == [IP_VERO] and ctx["ai"] == ["dev:dev-123"]


# ── /chiedi/stream ──

def test_stream_xff_falsificato_non_cambia_le_chiavi(ctx, monkeypatch):
    _stream_ctx(monkeypatch, ctx)
    for f in FALSI:
        r = ctx["c"].post("/chiedi/stream", json={"domanda": "perché la maionese impazzisce"},
                          headers=_h(f))
        assert r.status_code == 402
    assert set(ctx["ai"]) == {"ip:" + IP_VERO}      # limite AI (_chiave_rate senza device)
    assert set(ctx["gate"]) == {IP_VERO}            # IP passato al gate trial


def test_stream_limite_ai_messaggio_invariato(ctx):
    r = ctx["c"].post("/chiedi/stream", json={"domanda": "x"}, headers=_h("6.6.6.6"))
    assert r.status_code == 429
    assert r.get_json() == {"errore": "troppe_richieste",
                            "messaggio": "Troppe domande in poco tempo. Aspetta un momento."}
    assert ctx["ai"] == ["ip:" + IP_VERO]


# ── _chiave_rate (usata anche da /v1/genera-ricetta, foto-analisi, genera-ricetta-async) ──

def _chiave(headers, remoto="100.64.0.7"):
    app = flask.Flask(__name__)
    with app.test_request_context("/", headers=headers, environ_base={"REMOTE_ADDR": remoto}):
        return utils._chiave_rate()


def test_chiave_rate_xff_falsificato(monkeypatch):
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    assert {_chiave(_h(f)) for f in FALSI} == {"ip:" + IP_VERO}


def test_chiave_rate_casi_normali_invariati(monkeypatch):
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    assert _chiave(_h(dev="abc")) == "dev:abc"              # con device: il device, come prima
    assert _chiave(_h()) == "ip:" + IP_VERO                  # senza falsi: lo stesso IP di prima
    assert _chiave({}) == "ip:100.64.0.7"                    # senza header: la connessione


# ── registrazione, login, reset password ──

@pytest.mark.parametrize("rotta", ["/v1/auth/registra", "/v1/auth/login", "/v1/auth/reset-richiesta"])
def test_accesso_xff_falsificato_non_cambia_la_chiave(ctx, rotta):
    for f in FALSI:
        r = ctx["c"].post(rotta, json={"email": "a@example.com", "password": "unapassword8"},
                          headers=_h(f))
        assert r.status_code == 429
    assert set(ctx["ip"]) == {IP_VERO}


@pytest.mark.parametrize("rotta", ["/v1/auth/registra", "/v1/auth/login", "/v1/auth/reset-richiesta"])
def test_accesso_caso_normale_invariato(ctx, rotta):
    r = ctx["c"].post(rotta, json={"email": "a@example.com"}, headers=_h())
    assert r.status_code == 429
    assert ctx["ip"] == [IP_VERO]
