"""Trial della chat (3 domande gratis al giorno) contato anche per IP (revisore 19/12 sera).

Prima: per un anonimo con X-Device-Id il gate contava SOLO il device. X-Device-Id lo sceglie
il client: cambiandolo a ogni domanda, dallo stesso IP si ottenevano domande gratis senza fine.
Dopo: conta anche per IP del client (utils.ip_client, mai X-Forwarded-For a sinistra); nella
tabella trial_chat l'IP NON si salva in chiaro ma come impronta SHA-256. Tetto per rete:
routes.chat._TRIAL_LIMITE_IP. Il tetto per device/utente (3) non cambia.
Il DB vero (Postgres) è sostituito da un finto DB in memoria. Niente AI, niente rete."""
import hashlib

import flask
import pytest

import routes.chat as chat

IP_VERO = "93.40.1.2"


class _FintoCursore:
    def __init__(self, db):
        self.db = db
        self._ris = None

    def execute(self, sql, params=None):
        s = " ".join(sql.split())
        if self.db.get("rompi"):
            raise RuntimeError("connessione persa")
        if s.startswith("CREATE TABLE") or s.startswith("ALTER TABLE"):
            return
        if s.startswith("SELECT piano FROM utenti"):
            self._ris = ("free",)
            return
        if s.startswith("SELECT 1 FROM utenti WHERE id = %s AND attivo = TRUE FOR KEY SHARE"):
            self._ris = (1,)    # #790: auth.blocca_account, l'account esiste
            return
        if s.startswith("SELECT COUNT(*) FROM trial_chat"):
            righe = self.db["righe"]
            if "WHERE (user_id=%s OR device_id=%s)" in s:   # PR chiedi-token: quota account+dispositivo
                n = sum(1 for r in righe if r["user_id"] == params[0] or r["device_id"] == params[1])
            elif "WHERE user_id=%s" in s:
                n = sum(1 for r in righe if r["user_id"] == params[0])
            elif "WHERE device_id=%s" in s:
                n = sum(1 for r in righe if r["device_id"] == params[0])
            elif "WHERE ip=%s AND user_id IS NULL" in s:
                n = sum(1 for r in righe if r["ip"] == params[0] and r["user_id"] is None)
            elif "WHERE ip=%s" in s:
                n = sum(1 for r in righe if r["ip"] == params[0])
            else:
                raise AssertionError("query non prevista: " + s)
            self._ris = (n,)
            return
        if s.startswith("INSERT INTO trial_chat (user_id,ip,device_id)"):
            self.db["righe"].append({"user_id": params[0], "ip": params[1], "device_id": params[2]})
            self._ris = (len(self.db["righe"]),)
            return
        if s.startswith("INSERT INTO trial_chat (ip,device_id)"):
            self.db["righe"].append({"user_id": None, "ip": params[0], "device_id": params[1]})
            self._ris = (len(self.db["righe"]),)
            return
        raise AssertionError("query non prevista: " + s)

    def fetchone(self):
        return self._ris

    def close(self):
        pass


class _FintaConn:
    def __init__(self, db):
        self.db = db

    def cursor(self):
        return _FintoCursore(self.db)

    def commit(self):
        pass


@pytest.fixture
def ctx(monkeypatch):
    db = {"righe": []}
    monkeypatch.delenv("IP_PROXY_FIDATI", raising=False)
    monkeypatch.delenv("IP_FONTE", raising=False)
    monkeypatch.setattr(chat, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(chat, "_get_conn", lambda: _FintaConn(db))
    monkeypatch.setattr(chat, "_release_conn", lambda c: None)
    monkeypatch.setattr(chat, "_utente_da_token", lambda t: 7 if t == "tok-utente" else None)
    app = flask.Flask(__name__)
    db["app"] = app
    return db


def _gate(db, dev, ip=IP_VERO, ip_passato=None, token=""):
    """Chiama il gate come fanno /chiedi e /chiedi/stream. ip_passato = l'ip che la rotta
    passa al gate (prima della PR #801 era il primo elemento di X-Forwarded-For, falsificabile)."""
    h = {"X-Real-IP": ip, "X-Forwarded-For": ip}
    with db["app"].test_request_context("/chiedi", method="POST", headers=h):
        return chat._gate_trial_chat(token, dev, ip_passato if ip_passato is not None else ip)


def test_cambiare_device_id_non_aggira_il_trial_dallo_stesso_ip(ctx):
    concesse = 0
    for i in range(50):
        blocco, status, _ = _gate(ctx, f"dev-{i}")
        if blocco is None:
            concesse += 1
        else:
            assert status == 402
            assert blocco["trial_esaurito"] is True
    assert concesse == chat._TRIAL_LIMITE_IP


def test_ip_falsificato_passato_dalla_rotta_non_aggira(ctx):
    # anche se la rotta passasse al gate un IP scritto dal client (X-Forwarded-For a sinistra),
    # il conto per rete usa utils.ip_client(): cambiare device e XFF insieme non basta
    concesse = sum(1 for i in range(50)
                   if _gate(ctx, f"dev-{i}", ip_passato=f"6.6.6.{i}")[0] is None)
    assert concesse == chat._TRIAL_LIMITE_IP


def test_blocco_per_rete_dice_che_e_la_rete(ctx):
    for i in range(chat._TRIAL_LIMITE_IP):
        assert _gate(ctx, f"dev-{i}")[0] is None
    blocco, status, _ = _gate(ctx, "dev-nuovo")
    assert status == 402
    assert blocco["motivo"] == "rete"
    assert "rete" in blocco["messaggio"]


def test_tetto_per_device_invariato(ctx):
    # stesso device: dopo 3 domande è bloccato, come prima, anche cambiando IP
    for i in range(3):
        assert _gate(ctx, "dev-fisso", ip=f"93.40.2.{i}")[0] is None
    blocco, status, _ = _gate(ctx, "dev-fisso", ip="93.40.3.1")
    assert status == 402
    assert blocco["n_chat"] == 3
    assert blocco.get("motivo") == "device"


def test_reti_diverse_non_si_bruciano_il_trial(ctx):
    for i in range(chat._TRIAL_LIMITE_IP):
        _gate(ctx, f"dev-a{i}", ip="93.40.1.2")
    assert _gate(ctx, "dev-b", ip="93.40.9.9")[0] is None


def test_due_baristi_sulla_stessa_rete_hanno_ciascuno_le_3(ctx):
    # scelta consapevole (punto D): tetto per rete > tetto per device, così colleghi sullo
    # stesso wifi non si consumano a vicenda le 3 domande (finché la rete resta sotto la soglia)
    assert chat._TRIAL_LIMITE_IP >= 2 * 3
    for dev in ("barista-1", "barista-2"):
        for _ in range(3):
            assert _gate(ctx, dev)[0] is None


def test_l_ip_non_e_salvato_in_chiaro(ctx):
    _gate(ctx, "dev-a", ip="93.40.7.7")
    _gate(ctx, "", ip="93.40.7.8")
    _gate(ctx, "dev-c", ip="93.40.7.9", token="tok-utente")
    salvati = [r["ip"] for r in ctx["righe"]]
    assert len(salvati) == 3
    assert not any(ip in str(v) for v in salvati for ip in ("93.40.7.7", "93.40.7.8", "93.40.7.9"))
    assert salvati[0] == "h:" + hashlib.sha256(b"93.40.7.7").hexdigest()[:16]


def test_senza_device_conta_l_ip_con_tetto_3_come_prima(ctx):
    for _ in range(3):
        assert _gate(ctx, "")[0] is None
    assert _gate(ctx, "")[1] == 402


def test_utente_registrato_resta_contato_per_utente(ctx):
    # l'utente registrato gratuito ha le sue 3 (per user_id); la rete non lo blocca
    for i in range(chat._TRIAL_LIMITE_IP):
        _gate(ctx, f"dev-{i}")
    assert _gate(ctx, "dev-x", token="tok-utente")[0] is None


def test_db_giu_il_trial_resta_fail_closed(ctx):
    # regressione: era già fail-closed (503) e tale resta
    ctx["rompi"] = True
    blocco, status, _ = _gate(ctx, "dev-a")
    assert status == 503
    assert blocco["errore"] == "trial_non_verificabile"
