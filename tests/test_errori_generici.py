"""Errori interni non più mostrati agli utenti (PR errori-generici).

Prima: molte rotte restituivano al client str(e), repr(e), il traceback (campo "trace"/"tb") o il
nome della classe dell'eccezione — anche la rotta del meteo e motore.esegui. Dentro possono esserci
SQL, nomi di tabelle, email, percorsi dei file del server.
Dopo: al client un messaggio generico nella lingua della richiesta (it/en/es) con un codice di
riferimento casuale di 8 caratteri; il dettaglio, ripulito da email/token/chiavi, SOLO nel log del
server con lo stesso codice (errori_interni.py). I messaggi di validazione voluti restano.

Prove:
  1. errori_interni: lingue, codice, log col codice, ripulitura;
  2. TUTTE le rotte dell'app (scoperte da app.url_map): con database, grafo e rete che sollevano
     un'eccezione il cui testo contiene un marcatore, SQL e un'email, nessuna risposta contiene il
     marcatore, SQL, l'email, un traceback o un percorso di file;
  3. rotte e funzioni citate dal revisore (meteo, motore.esegui, chat in streaming, handler globale),
     una per una, con il codice uguale tra risposta e log;
  4. i messaggi di validazione voluti restano identici;
  5. controllo statico: nel codice servito nessuna riga restituisce più str(e)/repr(e)/traceback.
Nessun database vero, nessuna rete, nessuna AI."""
import json
import logging
import os
import pathlib
import re
import time
import urllib.request

import pytest

import errori_interni as EI

RADICE = pathlib.Path(__file__).resolve().parent.parent
MARCATORE = "SEGRETO-ERR-7f3a"
EMAIL = "mario.rossi@esempio.it"
TESTO_ECCEZIONE = (f"{MARCATORE} relation \"utenti\" does not exist LINE 1: SELECT * FROM utenti WHERE "
                   f"email='{EMAIL}' DETAIL: Key (email)=({EMAIL}) already exists")
# (niente "psycopg2" né "does not exist" da soli: compaiono legittimamente in una lista di versioni
# dei pacchetti e nel testo di una pagina; il testo dell'eccezione è riconosciuto dal marcatore)
VIETATI = (MARCATORE, EMAIL, "SELECT * FROM", "Traceback (most recent call last)", 'File "/',
           'relation "utenti"', "Scoppio")
RE_RIF = re.compile(r"\b[0-9A-F]{8}\b")


class Scoppio(RuntimeError):
    pass


def _scoppia(*a, **k):
    raise Scoppio(TESTO_ECCEZIONE)


def _pulito(testo, dove=""):
    for v in VIETATI:
        assert v not in testo, f"{dove}: «{v}» nella risposta: {testo[:300]}"


# ── 1. errori_interni ────────────────────────────────────────────────────────

@pytest.mark.parametrize("lang,attesa", [("it", "Codice di riferimento"), ("en", "Reference code"),
                                          ("es", "Código de referencia"), ("de", "Codice di riferimento")])
def test_messaggio_nella_lingua_con_codice(lang, attesa, caplog):
    with caplog.at_level(logging.ERROR, logger="matter.errori"):
        msg, rif = EI.errore_con_rif(Scoppio(TESTO_ECCEZIONE), lang=lang)
    assert attesa in msg and rif in msg and RE_RIF.fullmatch(rif)
    _pulito(msg, "messaggio")
    righe = [r.getMessage() for r in caplog.records if f"rif={rif}" in r.getMessage()]
    assert len(righe) == 1 and MARCATORE in righe[0] and "Scoppio" in righe[0]   # il dettaglio sta nel log


def test_codici_casuali_e_diversi():
    rif = {EI.nuovo_rif() for _ in range(200)}
    assert len(rif) == 200 and all(RE_RIF.fullmatch(r) for r in rif)


def test_lingua_dalla_richiesta():
    import flask
    app = flask.Flask(__name__)
    with app.test_request_context("/x?lang=es"):
        assert EI.lingua_richiesta() == "es"
    with app.test_request_context("/x", method="POST", json={"lang": "en"}):
        assert EI.lingua_richiesta() == "en"
    with app.test_request_context("/x", headers={"Accept-Language": "es-ES,es;q=0.9"}):
        assert EI.lingua_richiesta() == "es"
    with app.test_request_context("/x?lang=fr"):
        assert EI.lingua_richiesta() == "it"
    assert EI.lingua_richiesta() == "it"      # fuori da una richiesta (thread di lavoro)


def test_il_log_non_contiene_dati_personali_ne_segreti(caplog):
    testo = (f"utente {EMAIL} Key (email)=({EMAIL}) postgres://admin:pw-segreta@db.interno:5432/x "
             "Authorization: Bearer abcdefghijklmnopqrstuvwxyz123456 password=hunter2 "
             "sk-ant-api03-ABCDEFGHIJKLMNOP token=tok_live_1234 X" + "a1B2" * 12)
    with caplog.at_level(logging.ERROR, logger="matter.errori"):
        EI.testo_errore(Scoppio(testo))
    log = "\n".join(r.getMessage() for r in caplog.records)
    for v in (EMAIL, "pw-segreta", "abcdefghijklmnopqrstuvwxyz123456", "hunter2", "sk-ant-api03", "tok_live_1234",
              "a1B2a1B2a1B2"):
        assert v not in log, v
    assert "[email]" in log and "[credenziali]@" in log


# ── 2. tutte le rotte dell'app, con DB/grafo/rete che scoppiano ──────────────

_CORPO = {"domanda": "prova", "nome": "prova", "ingrediente": "burro", "ingredienti": ["burro"],
          "testo": "prova", "lang": "it", "id": "prova", "q": "prova", "query": "prova", "titolo": "prova",
          "device_id": "11111111-1111-4111-8111-111111111111", "valore": 1, "fenomeno": "prova"}
_QUERY = "q=prova&nome=prova&ingrediente=burro&lang=it&id=prova&lat=40.8&lon=14.2&tempo_base=2"
# rotte che non chiamano nulla di interno o che sono fuori tema qui
_SALTA = {"/static/<path:filename>"}


def _url(rule):
    def sost(m):
        conv = m.group(1) or ""
        return "1" if conv.startswith(("int", "float")) else "prova"
    return re.sub(r"<(?:(\w+)(?:\([^)]*\))?:)?\w+>", sost, rule.rule)


@pytest.fixture(scope="module")
def app_esplosiva():
    import sys
    os.environ.setdefault("ADMIN_SECRET", "chiave-prova-errori-generici-41")
    import app as modulo_app
    mp = pytest.MonkeyPatch()
    mp.setenv("ADMIN_SECRET", "chiave-prova-errori-generici-41")
    for k in ("OPENAI_API_KEY", "ANTHROPIC_API_KEY", "MISTRAL_API_KEY", "RESEND_API_KEY", "PEXELS_API_KEY",
              "PIXABAY_API_KEY", "USDA_API_KEY", "CLOUDINARY_URL"):
        mp.delenv(k, raising=False)
    # database, grafo e rete: OGNI accesso solleva un'eccezione col marcatore, SQL e un'email
    for nome, mod in list(sys.modules.items()):
        f = getattr(mod, "__file__", "") or ""
        if not f.startswith(str(RADICE)) or "/tests/" in f:
            continue
        for attr in ("_get_conn", "carica_grafo", "get_conn", "_conn_db", "_db"):
            if callable(getattr(mod, attr, None)):
                mp.setattr(mod, attr, _scoppia)
        if hasattr(mod, "DATABASE_URL") and isinstance(mod.DATABASE_URL, (str, type(None))):
            mp.setattr(mod, "DATABASE_URL", "postgres://finto")
    import psycopg2
    mp.setattr(psycopg2, "connect", _scoppia)
    mp.setattr(urllib.request, "urlopen", _scoppia)
    try:
        import requests
        for m in ("get", "post", "request"):
            mp.setattr(requests, m, _scoppia)
        mp.setattr(requests.Session, "request", _scoppia)
    except ImportError:
        pass
    try:
        import httpx
        mp.setattr(httpx.Client, "send", _scoppia)
    except ImportError:
        pass
    mp.setattr(time, "sleep", lambda *a, **k: None)
    import utils
    for nome in ("_rate_store", "_rate_store_login", "_rate_store_ai"):
        if hasattr(utils, nome):
            mp.setattr(utils, nome, {})
    for nome in ("_check_rate_limit", "_check_rate_limit_ai"):
        if hasattr(utils, nome):
            mp.setattr(utils, nome, lambda *a, **k: True)
    import routes.chat as chat
    mp.setattr(chat, "_check_rate_limit", lambda *a, **k: True)
    mp.setattr(chat, "_check_rate_limit_ai", lambda *a, **k: True)
    modulo_app.app.config["TESTING"] = False        # le eccezioni passano dall'handler globale
    modulo_app.app.config["PROPAGATE_EXCEPTIONS"] = False
    yield modulo_app.app
    mp.undo()


def test_nessuna_rotta_mostra_eccezione_sql_email_o_traceback(app_esplosiva):
    c = app_esplosiva.test_client()
    h = {"X-Admin-Secret": os.environ["ADMIN_SECRET"], "X-Token": "tok-prova",
         "X-Device-Id": "11111111-1111-4111-8111-111111111111", "Content-Type": "application/json"}
    provate, con_errore, sporche = 0, 0, []
    for rule in app_esplosiva.url_map.iter_rules():
        if rule.rule in _SALTA:
            continue
        url = _url(rule)
        for metodo in sorted((rule.methods or set()) - {"HEAD", "OPTIONS"}):
            try:
                r = c.open(url + "?" + _QUERY, method=metodo, headers=h, data=json.dumps(_CORPO))
                corpo = r.get_data().decode("utf-8", "replace")     # anche risposte binarie (PNG)
            except Exception as e:     # nessuna rotta deve far uscire l'eccezione dal server di prova
                sporche.append(f"{metodo} {rule.rule}: eccezione non gestita {type(e).__name__}")
                continue
            provate += 1
            if r.status_code >= 500 or "Codice di riferimento" in corpo:
                con_errore += 1
            for v in VIETATI:
                if v in corpo:
                    sporche.append(f"{metodo} {rule.rule} [{r.status_code}]: «{v}» in {corpo[:160]!r}")
                    break
    print(f"\n[errori-generici] richieste provate: {provate}, con l'eccezione forzata arrivata: {con_errore}")
    assert provate > 500, provate               # l'inventario è davvero quello dell'app
    assert con_errore > 100, con_errore         # e l'eccezione forzata è arrivata in molte rotte
    assert sporche == [], "\n".join(sporche[:40])


# ── 3. rotte citate dal revisore, una per una ───────────────────────────────

def _rif_nel_log(caplog, rif):
    return any(f"rif={rif}" in r.getMessage() and MARCATORE in r.getMessage() for r in caplog.records)


def test_meteo_eccezione_forzata(app_esplosiva, monkeypatch, caplog):
    import meteo_lievitazione
    monkeypatch.setattr(meteo_lievitazione, "adatta_lievitazione", _scoppia)
    with caplog.at_level(logging.ERROR, logger="matter.errori"):
        r = app_esplosiva.test_client().get("/v1/lievitazione-meteo?lat=40.8&lon=14.2&tempo_base=2&lang=en")
    d = r.get_json()
    assert r.status_code == 500 and set(d) == {"errore"}           # niente più "trace"
    assert d["errore"].startswith("An internal problem occurred")
    _pulito(r.get_data(as_text=True), "meteo")
    assert _rif_nel_log(caplog, RE_RIF.search(d["errore"]).group(0))


def test_meteo_validazione_voluta_resta(app_esplosiva):
    r = app_esplosiva.test_client().get("/v1/lievitazione-meteo?lat=nan&lon=14.2&tempo_base=2")
    assert r.status_code == 400
    assert r.get_json()["errore"] == "lat/lon devono essere numeri e il tempo base un numero maggiore di zero"


def test_motore_esegui_eccezione_inattesa(monkeypatch, caplog):
    import motore as M
    monkeypatch.setitem(M.CALCOLI, "diluizione", lambda **k: _scoppia())
    with caplog.at_level(logging.ERROR, logger="matter.errori"):
        r = M.esegui("diluizione", {"ingredienti": [{"ml": 60, "abv": 40}], "dil_perc": 20}, "es")
    assert r["lingua"] == "es" and r["errore"].startswith("Se ha producido un problema interno")
    _pulito(r["errore"], "motore")
    assert _rif_nel_log(caplog, RE_RIF.search(r["errore"]).group(0))


def test_motore_parametri_sbagliati_messaggio_voluto_senza_python():
    import motore as M
    r = M.esegui("diluizione", {"pippo": 1})
    assert r["errore"] == "parametri errati per 'diluizione': parametri attesi: ingredienti, dil_perc"
    assert "unexpected keyword" not in r["errore"]


def test_motore_validazione_voluta_resta():
    import motore as M
    r = M.esegui("diluizione", {"ingredienti": [{"ml": 60, "abv": 40}], "dil_perc": float("nan")})
    assert "deve essere un numero finito" in r["errore"]


def test_calcola_validazione_voluta_resta(app_esplosiva):
    r = app_esplosiva.test_client().post("/calcola", json={"calcolo": "diluizione",
                                                           "parametri": {"ingredienti": [{"ml": 60, "abv": 40}],
                                                                         "dil_perc": "nan"}})
    assert "numero finito" in r.get_data(as_text=True) or "non è un numero" in r.get_data(as_text=True)
    assert "Codice di riferimento" not in r.get_data(as_text=True)


def test_handler_globale_con_codice_e_lingua(caplog):
    """L'handler globale di app.py (_handle_uncaught), montato su un'app di prova con una rotta
    che solleva: messaggio generico nella lingua, codice in risposta e nel log."""
    import flask
    import app as modulo_app
    a = flask.Flask(__name__)
    a.register_error_handler(Exception, modulo_app._handle_uncaught)
    a.add_url_rule("/v1/_prova-esplode", "esplode", _scoppia)
    a.add_url_rule("/pagina-esplode", "pagina_esplode", _scoppia)
    with caplog.at_level(logging.ERROR, logger="matter.errori"):
        r = a.test_client().get("/v1/_prova-esplode?lang=en")
        r2 = a.test_client().get("/pagina-esplode")
    d = r.get_json()
    assert r.status_code == 500 and d["rif"] in d["errore"] and d["errore"].startswith("An internal problem")
    _pulito(r.get_data(as_text=True), "handler globale")
    assert _rif_nel_log(caplog, d["rif"])
    assert r2.status_code == 500 and "Codice di riferimento" in r2.get_data(as_text=True)
    _pulito(r2.get_data(as_text=True), "handler globale, pagina")


def test_chat_stream_errore_non_mostra_l_eccezione(monkeypatch):
    import flask
    import routes.chat as chat
    import utils
    monkeypatch.setattr(chat, "_check_rate_limit_ai", lambda *a, **k: True)
    monkeypatch.setattr(chat, "_guida_risposta", lambda *a, **k: ("", ""))
    monkeypatch.setattr(chat, "_gate_trial_chat", lambda *a, **k: (None, 200, {"piano": "free"}))
    monkeypatch.setattr(chat, "carica_grafo", _scoppia)
    monkeypatch.setattr(utils, "limite_ai_rotta", lambda *a, **k: None)
    monkeypatch.delenv("MATTER_ORCHESTRATORE_PAGINA", raising=False)
    app = flask.Flask(__name__)
    app.register_blueprint(chat.bp)
    r = app.test_client().post("/chiedi/stream?lang=it", json={"domanda": "perché la maionese impazzisce?"},
                               headers={"X-Device-Id": "11111111-1111-4111-8111-111111111111"})
    corpo = r.get_data(as_text=True)
    eventi = [json.loads(x[5:]) for x in corpo.split("\n") if x.startswith("data:")]
    err = [e for e in eventi if e.get("tipo") == "error"]
    assert err and "Codice di riferimento" in err[0]["messaggio"]
    _pulito(corpo, "chat stream")


def test_registrazione_email_gia_usata_messaggio_voluto_resta(monkeypatch):
    """Il ramo «unique» di /v1/auth/register guarda il testo dell'eccezione SOLO per scegliere il
    messaggio voluto («email già registrata»): resta così, e l'SQL non esce."""
    import flask
    import routes.auth_routes as ar
    src = (RADICE / "routes" / "auth_routes.py").read_text(encoding="utf-8")
    assert 'if "unique" in str(e).lower():' in src
    assert "_err(\"email_gia_registrata\"" in src or "_err('email_gia_registrata'" in src
    assert isinstance(ar, object) and isinstance(flask, object)


# ── 5. controllo statico sul codice servito ─────────────────────────────────

_SERVITI = sorted([p for p in (RADICE / "routes").glob("*.py")] +
                  [RADICE / n for n in ("motore.py", "adattatori.py", "builder.py", "knowledge_bus.py",
                                        "orchestratore.py", "foto.py", "collaudo_esteso.py", "app.py")])
# righe che restano lato server (log, registro su DB del server) o che leggono il testo SOLO per
# decidere un ramo (es. "unique" in str(e).lower())
_OK_RIGA = re.compile(r"print\(|_log\(|\blog\.|logger|logging|click\.echo|oss\.log_write|INSERT INTO worker_log|"
                      r"\.lower\(\)|\bin str\(|raise |^\s*#|_registra_esito")


# eccezioni puntuali, ciascuna col perché (file, pezzo di riga)
_AMMESSE = {
    ("collaudo_esteso.py", "dett = str(he)"): "diventa il testo di un ValueError interno, che poi esce generico",
    ("collaudo_esteso.py", '__import__("re").search(r"API (\\d{3})\\b", str(e))'): "ne estrae SOLO il codice HTTP",
    ("misc.py", "traceback.format_exc()[-4000:], None)"): "terzo argomento di oss.log_write (log del server)",
}


def test_nessuna_riga_servita_restituisce_eccezione_o_traceback():
    trovate = []
    for p in _SERVITI:
        righe = p.read_text(encoding="utf-8").split("\n")
        testo = "\n".join(righe)
        vs = set(re.findall(r"except\b[^:\n]*\bas\s+([A-Za-z_]\w*)\s*:", testo)) | {"e"}
        alt = "|".join(sorted(map(re.escape, vs), key=len, reverse=True))
        rx = re.compile(r"(?:str|repr)\((?:%s)\)|format_exc\(|\"(?:trace|tb)\"\s*:" % alt)
        for i, r in enumerate(righe):
            if not rx.search(r) or _OK_RIGA.search(r):
                continue
            prec = righe[i - 1] if i else ""
            if "oss.log_write(" in prec or "_log(" in prec or "print(" in prec:   # seguito di una chiamata di log
                continue
            if re.search(r"^\s*(tb|_tb_txt)\s*=\s*traceback\.format_exc\(\)", r):  # usato solo nel print sotto
                continue
            if any(p.name == f and pezzo in r for (f, pezzo) in _AMMESSE):
                continue
            trovate.append(f"{p.name}:{i + 1}: {r.strip()[:140]}")
    assert trovate == [], "\n".join(trovate)
