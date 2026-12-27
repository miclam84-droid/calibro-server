"""D0 M3 (25/12): credenziali MAI nell'indirizzo — filtro WSGI e scrubber di Sentry.

Fonte: D0 v2 §2.8 (D0-5) e §5 CA8; addendum D0-v2-ADDENDUM-SEI-CORREZIONI, punto 2 (Railway avvia
«gunicorn app:app» dal pannello: il filtro avvolge app.wsgi_app).

Le prove passano dall'oggetto WSGI COMPLETO dell'applicazione VERA (APP.test_client() chiama
APP.__call__ → APP.wsgi_app, cioè il filtro) e, per gli indirizzi grezzi, da un server HTTP vero
(werkzeug in un thread) con richieste scritte a mano. Postgres VERO usa e getta per la revoca.
"Prima di qualunque log dell'app": si sostituiscono con spie Flask.full_dispatch_request (che
esegue before_request, la rotta e after_request), i gestori di errore e oss.log_write (app_logs).
Sentry non è installato in questo ambiente: lo scrubber si prova sulle funzioni, e un modulo
sentry_sdk finto registra chi lo chiama.
"""
import http.client
import sys
import threading
import types
from urllib.parse import quote

import pytest

import collegamento as C
import filtro_credenziali as F
import oss
from app import app as APP

from test_cancella_account import pg  # noqa: F401  (fixture)
from test_d0_m1_collegamento import base, amb, _sql, _nuovo_collegamento, _accessi  # noqa: F401

CHIAVE = "chiave-servizio-solo-test-d0m3-filtro"


@pytest.fixture
def spie(monkeypatch):
    """Registra ogni passaggio dentro Flask e ogni scrittura in app_logs o su Sentry."""
    visti = []
    vero = APP.full_dispatch_request
    monkeypatch.setattr(APP, "full_dispatch_request", lambda: visti.append("flask") or vero())
    monkeypatch.setattr(oss, "log_write", lambda *a, **k: visti.append("app_logs"))
    finto = types.ModuleType("sentry_sdk")
    for nome in ("capture_event", "capture_exception", "capture_message", "add_breadcrumb"):
        setattr(finto, nome, lambda *a, _n=nome, **k: visti.append("sentry:" + _n))
    monkeypatch.setitem(sys.modules, "sentry_sdk", finto)
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)
    return visti


def _forme(token):
    """CA8: ?token=, nel percorso, %-codificato una, due e tre volte, maiuscole, «+» e frammenti."""
    uno = quote(token, safe="")
    due = quote(quote("?t=" + token, safe=""), safe="")
    return [
        "/v1/cifra/ricette?token=" + token,
        "/v1/cifra/ricette?access_token=" + token + "&x=1",
        "/v1/cifra/ingrediente/" + token,
        "/v1/sicurezza?q=" + uno,
        "/v1/sicurezza?q=" + quote(uno, safe=""),
        "/v1/sicurezza?q=" + due,
        "/v1/sicurezza?q=" + quote(quote(quote(token, safe=""), safe=""), safe=""),
        "/nuovo?a=+" + token + "+",
        "/v1/sicurezza?q=" + "%6D%74%63%31%5F" + token[5:],        # il prefisso codificato
    ]


def test_ca8_token_nell_indirizzo_400_prima_di_flask_e_revoca(amb, spie):
    for i, percorso in enumerate(_forme("X")):                   # forma dei percorsi, token messo dopo
        cid, tok = _nuovo_collegamento(amb, attivita="att-url-%d" % i)
        percorso = _forme(tok)[i]
        r = APP.test_client().get(percorso, headers={"Authorization": "Bearer " + tok})
        assert r.status_code == 400, percorso
        assert r.data == F.TESTO_RIFIUTO and r.headers["Cache-Control"] == "no-store"
        assert tok not in r.get_data(as_text=True)
        assert spie == [], (percorso, spie)                       # né Flask, né app_logs, né Sentry
        # compromesso: collegamento e TUTTI i suoi token revocati, una riga nel registro
        assert _sql(amb, "SELECT stato, revocato_da, motivo FROM collegamento WHERE id = %s", (cid,)) == [
            ("revocato", "automatica", "token_in_url")]
        assert _sql(amb, "SELECT count(*) FROM collegamento_token WHERE collegamento_id = %s "
                         "AND revocato_il IS NULL", (cid,)) == [(0,)]
        riga = _sql(amb, "SELECT categoria, meccanismo, codice, motivo, impronta FROM collegamento_accessi "
                         "WHERE collegamento_id = %s", (cid,))
        assert riga == [("non_autorizzato", "nessuno", 400, "token_in_url", C.impronta(tok))]
    testo = repr(_accessi(amb)) + repr(_sql(amb, "SELECT * FROM collegamento_token"))
    assert "mtc1_" not in testo                                   # CA9: mai il token in chiaro


def test_token_in_url_poi_401_e_anche_il_token_in_grazia_muore(amb, spie, monkeypatch):
    cid, vecchio = _nuovo_collegamento(amb)
    cur_c = amb()
    cur = cur_c.cursor()
    cur.execute("SELECT id FROM collegamento_token WHERE collegamento_id = %s", (cid,))
    nuovo, _nid = C.emetti_token(cur, cid, sostituisce=cur.fetchone()[0])        # rinnovo: vecchio in grazia
    cur_c.commit()
    cur_c.close()
    assert APP.test_client().get("/v1/sicurezza?t=" + vecchio).status_code == 400
    monkeypatch.setattr(APP, "full_dispatch_request", APP.__class__.full_dispatch_request.__get__(APP))
    for t in (vecchio, nuovo):
        r = APP.test_client().post("/v1/sicurezza", json={}, headers={"Authorization": "Bearer " + t,
                                                                      "X-Real-IP": "10.44.0.1"})
        assert r.status_code == 401 and r.get_json()["azione"] == "collega_matter"


def test_solo_il_prefisso_basta_per_il_rifiuto(amb, spie):
    """Rifiuto anche quando non c'è un token intero (prefisso, maiuscole: un token con le lettere
    cambiate non è più quel token, quindi non c'è niente da revocare)."""
    _cid, tok = _nuovo_collegamento(amb)
    for percorso in ("/v1/sicurezza?x=mtc1_", "/v1/sicurezza?x=MTC1_abc", "/nuovo/mtc1_corto",
                     "/v1/sicurezza?x=%256d%2574c1_zz", "/qualunque/pagina?" + tok.upper()):
        r = APP.test_client().get(percorso)
        assert r.status_code == 400 and r.data == F.TESTO_RIFIUTO, percorso
    assert spie == []
    assert _sql(amb, "SELECT count(*) FROM collegamento_accessi") == [(0,)]       # niente da revocare
    assert _sql(amb, "SELECT stato FROM collegamento") == [("attivo",)]


def test_chiave_di_servizio_nell_indirizzo_400_senza_eco(amb, spie):
    for percorso in ("/v1/sicurezza?key=" + CHIAVE, "/v1/cifra/ricette/" + CHIAVE,
                     "/x?k=" + quote(quote(CHIAVE, safe=""), safe=""), "/nuovo?s=" + CHIAVE):
        r = APP.test_client().get(percorso)
        assert r.status_code == 400 and CHIAVE not in r.get_data(as_text=True), percorso
    assert spie == []


def test_senza_database_il_rifiuto_resta(spie, monkeypatch):
    import config
    monkeypatch.setattr(config, "DATABASE_URL", "")
    tok, _h = C.genera_token()
    r = APP.test_client().get("/v1/cifra/ricette?token=" + tok)
    assert r.status_code == 400 and spie == []


def test_indirizzi_normali_passano_dal_filtro(spie):
    for percorso in ("/nuovo", "/v1/sicurezza?nome=mtc_1&q=mtc1", "/static/matter3.css"):
        r = APP.test_client().get(percorso)
        assert r.status_code != 400 or r.data != F.TESTO_RIFIUTO, percorso
    assert "flask" in spie


def test_server_http_vero_indirizzo_grezzo(amb, spie):
    """RAW_URI/REQUEST_URI dal server vero: percorsi con %2F e doppie codifiche che il client di
    test normalizzerebbe. Richieste scritte a mano su un socket."""
    from werkzeug.serving import make_server
    server = make_server("127.0.0.1", 0, APP, threaded=True)          # l'oggetto WSGI completo
    threading.Thread(target=server.serve_forever, daemon=True).start()
    try:
        for i, forma in enumerate(("/v1/cifra%2Fricette%253Ftoken%253D{t}", "/v1/sicurezza?a=%252B{t}",
                                   "/v1/ricetta/1%2F{t}")):
            cid, tok = _nuovo_collegamento(amb, attivita="att-raw-%d" % i)
            c = http.client.HTTPConnection("127.0.0.1", server.server_port, timeout=10)
            c.putrequest("GET", forma.format(t=tok), skip_accept_encoding=True)
            c.endheaders()
            r = c.getresponse()
            corpo = r.read()
            c.close()
            assert r.status == 400 and corpo == F.TESTO_RIFIUTO, forma
            assert _sql(amb, "SELECT stato FROM collegamento WHERE id = %s", (cid,)) == [("revocato",)]
    finally:
        server.shutdown()
    assert spie == []


def test_il_filtro_e_l_involucro_piu_esterno_di_wsgi_app():
    assert isinstance(APP.wsgi_app, F.FiltroCredenzialiURL)
    sorgente = open(__import__("app").__file__).read()
    assert sorgente.rstrip().endswith('app.run(debug=_debug, port=5001)')
    dopo = sorgente[sorgente.index("app.wsgi_app = _FiltroCredenzialiURL(app.wsgi_app)"):]
    assert "wsgi_app" not in dopo.split("\n", 1)[1]                   # nessun involucro dopo il filtro
    assert "before_send=_filtro_cred.pulisci_evento" in sorgente
    assert "before_send_transaction=_filtro_cred.pulisci_transazione" in sorgente


# ═══════════════════ scrubber di Sentry ═══════════════════

def _evento(tok):
    return {
        "request": {"url": "https://matterlab.app/v1/cifra/ricette?token=" + tok,
                    "query_string": "token=" + tok + "&email=uno@example.com",
                    "headers": {"Authorization": "Bearer " + tok, "X-User-Email": "uno@example.com",
                                "X-Admin-Secret": "s", "Cookie": "a=b", "User-Agent": "prova"},
                    "data": {"token": tok}, "cookies": {"a": "b"}},
        "message": "errore per uno@example.com con " + tok + " e " + CHIAVE,
        "exception": {"values": [{"value": "KeyError: '%s'" % tok.upper()}]},
        "breadcrumbs": {"values": [{"message": "GET /v1/x?k=" + CHIAVE}, {"data": {"url": "/y?t=" + tok}}]},
        "extra": {"lista": ["mtc1_corto", "altro@example.org"]},
    }


def test_scrubber_toglie_token_chiavi_email_e_query(monkeypatch):
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)
    tok, _h = C.genera_token()
    e = F.pulisci_evento(_evento(tok))
    testo = repr(e)
    for vietato in (tok, tok.upper(), tok[5:], "mtc1_", "MTC1_", CHIAVE, "@", "example"):
        assert vietato not in testo, vietato
    assert e["request"]["url"] == "https://matterlab.app/v1/cifra/ricette"
    assert set(e["request"]["headers"]) == {"User-Agent"}
    assert "query_string" not in e["request"] and "data" not in e["request"]


def test_scrubber_scarta_le_transazioni_con_un_token_anche_codificato(monkeypatch):
    monkeypatch.setenv("MATTER_SERVICE_KEY", CHIAVE)
    tok, _h = C.genera_token()
    assert F.pulisci_transazione({"transaction": "/v1/x", "request": {"url": "/v1/x?t=" + tok}}) is None
    assert F.pulisci_transazione({"transaction": "/v1/x?t=" + quote(quote(tok, safe=""), safe="")}) is None
    t = F.pulisci_transazione({"transaction": "/v1/sicurezza", "request": {"url": "/v1/sicurezza?a=1",
                                                                         "query_string": "a=1"}})
    assert t == {"transaction": "/v1/sicurezza", "request": {"url": "/v1/sicurezza"}}
