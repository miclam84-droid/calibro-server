"""G2+G3 — correzioni chieste dal revisore il 17/12 (approvazione condizionata della PR #781).

1) XSS: inventario di ogni punto dove testo dell'utente o dell'AI finisce in HTML, e per
   ognuno un test con due payload (<img onerror> e "><script>):
     A. pagina /admin/assistenza — elenco richieste di supporto (domanda, email, piano, user_id)
     B. pagina /admin/assistenza — chat recenti (domanda, esito)
     C. scheda utente (user_id, email, piano, richieste: testo ed esito)
     D. bozza generata dall'AI (textarea, solo .value)
     E. email all'amministratore da /v1/supporto (oggetto e corpo)
     F. email all'utente da «invia» (oggetto e corpo)
     G. risposta di /v1/supporto mostrata nell'app (static/matter.js usa textContent: solo verifica)
   Gli endpoint JSON non mandano più HTML: mandano dati, e la pagina li mette nel DOM solo con
   textContent / .value. Un test statico controlla che lo script della pagina non usi
   innerHTML, outerHTML, insertAdjacentHTML, document.write. Un test con Chromium (Playwright)
   apre davvero la pagina servita in locale con dati finti e controlla che i payload compaiano
   come testo e non vengano eseguiti (si salta se Playwright/Chromium non sono installati, come in CI).
2) Le vecchie rotte con la chiave nell'URL (su master: GET /admin/assistenza, GET
   /admin/assistenza/<id> anche con ?genera=1, POST /admin/assistenza/<id>/invia) non
   restituiscono dati con ?s=CHIAVE_GIUSTA; i 4 nuovi endpoint rifiutano ?s= anche con la chiave giusta.
Nessun Postgres: connessioni finte."""
import os
import re
import sys
import threading
import types

import flask
import pytest

import oss
import routes.admin as admin
import routes.misc as misc
from test_g2g3_supporto import ConnFinta

SEGRETO = "segreto-test-1712"
P_IMG = "<img src=x onerror=window.__xss=1;alert(1)>"
P_SCRIPT = '"><script>window.__xss=2;alert(2)</script>'
PAYLOAD = [P_IMG, P_SCRIPT]
UID_OSTILE = '42"><img src=x onerror=window.__xss=3>'   # senza "/" (non passerebbe dal routing)
EMAIL_OSTILE = 'evil@x.it"><img src=x onerror=window.__xss=4>'
AI_OSTILE = "Ciao! " + P_IMG + " " + P_SCRIPT
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TEMPLATES = os.path.join(ROOT, "templates")
H = {"X-Admin-Secret": SEGRETO}


def _esc(s):
    import html
    return html.escape(s, quote=True)


def _risposte():
    return [
        ("tipo='supporto' AND l.ts", [
            (UID_OSTILE, "supporto " + P_IMG, "2026-12-17 10:00:00", EMAIL_OSTILE, "free" + P_SCRIPT),
            (None, "anonimo " + P_SCRIPT, "2026-12-17 09:00:00", "—", "free"),
        ]),
        ("tipo IN ('risposta','fallback')", [("chat " + P_IMG, "2026-12-17 08:00:00", "ok" + P_SCRIPT)]),
        ("FROM utenti WHERE", [(EMAIL_OSTILE, "pro" + P_IMG)]),
        ("tipo='supporto' AND user_id", [("richiesta " + P_SCRIPT, "2026-12-17 10:00:00", "ricevuto" + P_IMG)]),
    ]


class _AnthropicFinto:
    chiamate = []

    def __init__(self, *a, **k):
        self.messages = self

    def create(self, **k):
        _AnthropicFinto.chiamate.append(k)
        return types.SimpleNamespace(content=[types.SimpleNamespace(text=AI_OSTILE)])


@pytest.fixture
def pannello(monkeypatch):
    stato = {"conn": ConnFinta(risposte=_risposte()), "email": []}
    _AnthropicFinto.chiamate = []
    monkeypatch.setenv("ADMIN_SECRET", SEGRETO)
    monkeypatch.setattr(admin, "DATABASE_URL", "postgres://finto", raising=False)
    monkeypatch.setattr(admin, "_get_conn", lambda: stato["conn"])
    monkeypatch.setattr(admin, "_release_conn", lambda c: None)
    monkeypatch.setattr(admin, "_invia_email_resend", lambda **k: stato["email"].append(k) or True)
    monkeypatch.setitem(sys.modules, "anthropic", types.SimpleNamespace(Anthropic=_AnthropicFinto))
    app = flask.Flask(__name__, template_folder=TEMPLATES)
    app.register_blueprint(admin.bp)
    stato["app"] = app
    stato["client"] = app.test_client()
    return stato


def _nessun_payload_attivo(testo):
    """Nessun payload compare in forma attiva (non escapata) nel testo dato."""
    for p in PAYLOAD + [UID_OSTILE, EMAIL_OSTILE]:
        assert p not in testo, f"payload non escapato: {p!r}"


def _chiavi(o, out=None):
    out = set() if out is None else out
    if isinstance(o, dict):
        for k, v in o.items():
            out.add(k)
            _chiavi(v, out)
    elif isinstance(o, list):
        for v in o:
            _chiavi(v, out)
    return out


# ── 1. XSS: le API mandano DATI, non HTML ──────────────────────────────────

def test_A_B_elenco_manda_dati_non_html(pannello):
    r = pannello["client"].get("/admin/assistenza/api/elenco", headers=H)
    assert r.status_code == 200
    assert r.mimetype == "application/json"
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    d = r.get_json()
    assert not any(k.endswith("_html") for k in _chiavi(d)), "l'API non deve più mandare HTML"
    sup = d["supporti"]
    # il dato arriva intatto: è la pagina che lo mette nel DOM come testo
    assert sup[0]["domanda"] == "supporto " + P_IMG
    assert sup[0]["user_id"] == UID_OSTILE
    assert sup[0]["email"] == EMAIL_OSTILE and sup[0]["piano"] == "free" + P_SCRIPT
    assert sup[1]["user_id"] is None and "email" not in sup[1]   # anonimo: niente email
    chat = d["chat"]
    assert chat[0]["domanda"] == "chat " + P_IMG and chat[0]["esito"] == "ok" + P_SCRIPT
    assert set(chat[0]) == {"domanda", "ts", "esito"}            # chat: niente email né user_id
    assert d["n_supporti"] == 2 and d["n_chat"] == 1


def test_C_scheda_manda_dati_non_html(pannello):
    r = pannello["client"].get("/admin/assistenza/api/utente/42", headers=H)
    assert r.status_code == 200
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    d = r.get_json()
    assert not any(k.endswith("_html") for k in _chiavi(d))
    assert d["ha_richieste"] is True
    assert d["email"] == EMAIL_OSTILE and d["piano"] == "pro" + P_IMG
    assert d["richieste"][0]["testo"] == "richiesta " + P_SCRIPT
    assert d["richieste"][0]["esito"] == "ricevuto" + P_IMG


def test_C_scheda_senza_richieste_nasconde_email(pannello):
    pannello["conn"].risposte = [("FROM utenti WHERE", [("mario@example.it", "pro")])]
    d = pannello["client"].get("/admin/assistenza/api/utente/42", headers=H).get_json()
    assert d["ha_richieste"] is False and d["email"] is None and d["richieste"] == []


def test_D_bozza_ai_solo_testo(pannello):
    r = pannello["client"].post("/admin/assistenza/api/utente/42/genera", headers=H, json={})
    assert r.status_code == 200
    assert r.headers.get("X-Content-Type-Options") == "nosniff"
    d = r.get_json()
    assert set(d) == {"risposta_ai"}
    assert d["risposta_ai"] == AI_OSTILE
    # il prompt non contiene l'email (privacy)
    prompt = _AnthropicFinto.chiamate[0]["messages"][0]["content"]
    assert "evil@x.it" not in prompt


@pytest.mark.parametrize("payload", PAYLOAD)
def test_F_email_all_utente_da_invia(pannello, payload):
    r = pannello["client"].post("/admin/assistenza/api/utente/42/invia", headers=H,
                                json={"testo": "riga1\n" + payload, "email": "altro@attaccante.it"})
    assert r.status_code == 200
    em = pannello["email"][0]
    assert em["subject"] == "Risposta dal supporto Matter"      # oggetto fisso
    assert em["to"] == EMAIL_OSTILE                              # dal DB, non dal client
    _nessun_payload_attivo(em["body_html"])
    assert _esc(payload) in em["body_html"]
    assert "<script" not in em["body_html"] and "<img" not in em["body_html"]
    assert em["body_text"] == "riga1\n" + payload                # testo semplice: nessun HTML


# ── E. email all'amministratore da /v1/supporto ───────────────────────────

@pytest.fixture
def supporto(monkeypatch):
    stato = {"conn": ConnFinta(), "email": [], "utente": None, "log": []}
    monkeypatch.setattr(misc, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(misc, "_get_conn", lambda: stato["conn"])
    monkeypatch.setattr(misc, "_release_conn", lambda c: None)
    monkeypatch.setattr(misc, "_utente_da_token", lambda tok: stato["utente"])
    monkeypatch.setattr(misc, "_haiku_raw", lambda *a, **k: "Eco: " + P_IMG)
    monkeypatch.setattr(misc, "_invia_email_resend", lambda **k: stato["email"].append(k) or True)
    monkeypatch.setattr(oss, "log_write", lambda *a, **k: stato["log"].append(a))
    app = flask.Flask(__name__)
    app.register_blueprint(misc.bp)
    stato["client"] = app.test_client()
    return stato


@pytest.mark.parametrize("payload", PAYLOAD)
@pytest.mark.parametrize("utente", [None, 42])
def test_E_email_admin_oggetto_e_corpo(supporto, payload, utente):
    supporto["utente"] = utente
    r = supporto["client"].post("/v1/supporto", json={"testo": "aiuto " + payload})
    assert r.status_code == 200
    em = supporto["email"][0]
    assert em["subject"] == "⚠ Nuova richiesta supporto — Matter"   # oggetto fisso, niente testo utente
    _nessun_payload_attivo(em["body_html"])
    assert _esc("aiuto " + payload) in em["body_html"]
    assert "<script" not in em["body_html"] and "<img" not in em["body_html"]


def test_G_widget_supporto_usa_textcontent():
    """La risposta di /v1/supporto nell'app è mostrata con textContent (nessun HTML)."""
    js = open(os.path.join(ROOT, "static", "matter.js"), encoding="utf-8").read()
    i = js.index("async function inviaSupporto(")
    corpo = js[i:js.index("\n}\n", i)]
    assert "fb.textContent=d.risposta" in corpo
    assert "innerHTML" not in corpo and "insertAdjacentHTML" not in corpo


# ── 1. XSS: lo script della pagina non usa API che interpretano HTML ───────

SINK_HTML = ["innerHTML", "outerHTML", "insertAdjacentHTML", "document.write",
             "createContextualFragment", "DOMParser", "srcdoc", "eval(", "new Function"]


def _script_pagina():
    t = open(os.path.join(TEMPLATES, "admin-assistenza.html"), encoding="utf-8").read()
    script = re.findall(r"<script[^>]*>(.*?)</script>", t, flags=re.S)
    assert len(script) == 1
    return t, script[0]


def test_template_nessun_sink_html():
    t, js = _script_pagina()
    for sink in SINK_HTML:
        assert sink not in js, f"lo script della pagina usa {sink}"
    assert "textContent" in js
    # nessun attributo on...= costruito da stringhe e nessun template Jinja con dati
    assert "setAttribute(\"on" not in js and "setAttribute('on" not in js
    assert "{{" not in t and "{%" not in t


# ── 1. XSS: prova vera nel browser (Chromium via Playwright) ───────────────

def _avvia_server(app):
    from werkzeug.serving import make_server
    srv = make_server("127.0.0.1", 0, app, threaded=True)
    th = threading.Thread(target=srv.serve_forever, daemon=True)
    th.start()
    return srv


def test_pagina_nel_browser_payload_come_testo(pannello):
    sync_api = pytest.importorskip("playwright.sync_api")
    srv = _avvia_server(pannello["app"])
    base = f"http://127.0.0.1:{srv.server_port}"
    dialoghi = []
    try:
        try:
            pw = sync_api.sync_playwright().start()
        except Exception as e:
            pytest.skip(f"Playwright non avviabile: {e}")
        try:
            try:
                browser = pw.chromium.launch()
            except Exception as e:
                pytest.skip(f"Chromium non disponibile: {e}")
            page = browser.new_page()
            page.on("dialog", lambda d: (dialoghi.append(d.message), d.dismiss()))

            # vecchio link con la chiave: la pagina la toglie dalla barra senza leggerla
            page.goto(base + "/admin/assistenza?s=" + SEGRETO)
            assert "s=" not in page.url
            assert page.input_value("#sec") == ""

            page.fill("#sec", SEGRETO)
            page.click("#carica")
            page.wait_for_selector("#supporti .sup-row")
            sup = page.inner_text("#supporti")
            chat = page.inner_text("#chat")
            assert "supporto " + P_IMG in sup and "anonimo " + P_SCRIPT in sup
            assert EMAIL_OSTILE in sup and "free" + P_SCRIPT in sup
            assert "chat " + P_IMG in chat and "ok" + P_SCRIPT in chat
            assert "@" not in chat

            page.click("#supporti button")
            page.wait_for_selector("#vista-scheda:not([hidden]) #richieste .msg")
            acc = page.inner_text("#account")
            ric = page.inner_text("#richieste")
            assert UID_OSTILE in acc and EMAIL_OSTILE in acc and "pro" + P_IMG in acc
            assert "richiesta " + P_SCRIPT in ric and "ricevuto" + P_IMG in ric

            page.click("#genera")
            page.wait_for_selector("#box-risposta:not([hidden])")
            assert page.input_value("#risposta") == AI_OSTILE

            page.click("#invia")
            page.wait_for_function("document.getElementById('stato').textContent.indexOf('inviata') >= 0")
            page.wait_for_timeout(300)   # lascia il tempo a eventuali onerror di scattare

            # nessun elemento iniettato, nessuno script eseguito, nessun alert
            assert page.evaluate("document.querySelectorAll('main img, main script').length") == 0
            assert page.evaluate("typeof window.__xss") == "undefined"
            assert dialoghi == []
            browser.close()
        finally:
            pw.stop()
    finally:
        srv.shutdown()
    em = pannello["email"][0]
    assert em["to"] == EMAIL_OSTILE
    _nessun_payload_attivo(em["body_html"])


# ── 2. Vecchie rotte con la chiave nell'URL (elenco da origin/master:routes/admin.py) ──
# Su master esistevano: GET /admin/assistenza (dati nella pagina), GET /admin/assistenza/<id>
# (scheda, con ?genera=1 chiamava Sonnet), POST /admin/assistenza/<id>/invia (email dal form).
# Tutte accettavano ?s=CHIAVE tramite _admin_autenticato().

def _nessun_dato(pannello, corpo):
    assert pannello["conn"].eseguite == [], "nessuna query al database"
    assert pannello["email"] == [], "nessuna email inviata"
    assert _AnthropicFinto.chiamate == [], "nessuna chiamata all'AI"
    for segno in ["evil@x.it", "window.__xss", "__xss", "mario@"]:   # ogni riga finta contiene __xss
        assert segno not in corpo
    assert SEGRETO not in corpo


@pytest.mark.parametrize("query", ["?s=" + SEGRETO, "?s=" + SEGRETO + "&genera=1"])
def test_vecchia_pagina_elenco_con_s_non_da_dati(pannello, query):
    r = pannello["client"].get("/admin/assistenza" + query)
    # la pagina esiste ancora ma è un guscio vuoto: i dati arrivano solo dalle API con header
    assert r.status_code == 200
    _nessun_dato(pannello, r.get_data(as_text=True))


@pytest.mark.parametrize("metodo,url,kw", [
    ("get", "/admin/assistenza/42?s=" + SEGRETO, {}),
    ("get", "/admin/assistenza/42?s=" + SEGRETO + "&genera=1", {}),
    ("head", "/admin/assistenza/42?s=" + SEGRETO, {}),
    ("post", "/admin/assistenza/42/invia?s=" + SEGRETO,
     {"data": {"email": "vittima@x.it", "testo_risposta": "ciao"}}),
    ("get", "/admin/assistenza/42/invia?s=" + SEGRETO, {}),
    # anche con la chiave giusta nell'header le vecchie rotte non esistono più
    ("get", "/admin/assistenza/42", {"headers": H}),
    ("post", "/admin/assistenza/42/invia", {"headers": H, "data": {"email": "v@x.it", "testo_risposta": "c"}}),
])
def test_vecchie_rotte_scheda_e_invia_con_s(pannello, metodo, url, kw):
    r = getattr(pannello["client"], metodo)(url, **kw)
    assert r.status_code in (403, 404, 405)
    _nessun_dato(pannello, r.get_data(as_text=True))


NUOVI = [("get", "/admin/assistenza/api/elenco", {}),
         ("get", "/admin/assistenza/api/utente/42", {}),
         ("post", "/admin/assistenza/api/utente/42/genera", {"json": {}}),
         ("post", "/admin/assistenza/api/utente/42/invia", {"json": {"testo": "ciao"}})]


@pytest.mark.parametrize("metodo,url,kw", NUOVI)
@pytest.mark.parametrize("header", [None, "sbagliata", ""])
def test_nuovi_endpoint_rifiutano_s_giusta(pannello, metodo, url, kw, header):
    if header is not None:
        kw = dict(kw, headers={"X-Admin-Secret": header})
    r = getattr(pannello["client"], metodo)(url + "?s=" + SEGRETO, **kw)
    assert r.status_code == 403
    _nessun_dato(pannello, r.get_data(as_text=True))


@pytest.mark.parametrize("metodo,url,kw", NUOVI)
def test_nuovi_endpoint_rifiutano_s_giusta_anche_in_form(pannello, metodo, url, kw):
    """Né in query, né nel corpo di un form: solo l'header."""
    r = getattr(pannello["client"], metodo)(url, data={"s": SEGRETO})
    assert r.status_code == 403
    _nessun_dato(pannello, r.get_data(as_text=True))


@pytest.fixture(autouse=True)
def _pannello_acceso_per_questi_test(monkeypatch):
    # Revisore 19/12: in produzione il pannello è spento di default. Questi test verificano
    # il suo comportamento quando verrà riacceso (ASSISTENZA_PANNELLO_ATTIVO=1).
    monkeypatch.setenv("ASSISTENZA_PANNELLO_ATTIVO", "1")
