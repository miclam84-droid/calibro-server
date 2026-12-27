"""D0 M1 — correzioni del revisore 25/12 sera: comportamento sotto CONCORRENZA, thread veri.

1. Limite dei 401 per IP (LIMITE_401_IP = 30 ogni 15 minuti). Prima il limite stava solo nel
   controllo preventivo (conteggio() >= 30) e il contatore saliva con limite 10**9: due richieste
   simultanee che leggevano entrambe 29 davano due 401 (contatore a 31). Ora il limite lo applica
   l'UPSERT atomico (conta_rifiuto_401 → consuma con LIMITE_401_IP): oltre il limite la risposta
   è 429 troppi_rifiuti e il contatore non sale. Si prova col contatore a 29 e molte richieste
   simultanee: al massimo 30 rifiuti 401 in tutto, tutte le altre 429. Due varianti:
   - «attivo»: il controllo preventivo c'è (come in esercizio);
   - «neutralizzato»: il controllo preventivo risponde sempre 0, cioè il caso peggiore in cui
     tutte le richieste lo superano prima che una scriva; la garanzia deve reggere lo stesso,
     perché viene solo dall'UPSERT.
2. Revoca concorrente: blocca le richieste SUCCESSIVE (401, rotta mai eseguita) ma NON
   interrompe una richiesta già autorizzata la cui rotta è in corso (comportamento documentato
   nel decoratore). La revoca non aspetta la richiesta in corso: nessun lucchetto in comune.

Database: Postgres VERO, locale e usa-e-getta (fixture del modulo test_d0_m1_collegamento),
schema dal comando vero. Applicazione vera, decoratore sulle 6 rotte vere (fixture `chiamate`).
"""
import threading

import pytest
from flask import g, jsonify

import collegamento as C
from app import app as APP

from test_d0_m1_collegamento import (amb, base, chiamate, pg,  # noqa: F401  (fixture)
                                     _lontano_dal_bordo, _nuovo_collegamento, _sql)

IP_EDGE = "203.0.113.77"
SIMULTANEE = 24


def _simultanee(n, headers):
    """n richieste GET /v1/cifra/ricette partite insieme (barriera), ognuna nel suo thread."""
    barriera = threading.Barrier(n)
    esiti, errori = [None] * n, []

    def lavora(i):
        try:
            client = APP.test_client()
            barriera.wait(timeout=30)
            r = client.get("/v1/cifra/ricette", headers=headers)
            esiti[i] = (r.status_code, (r.get_json() or {}).get("codice"))
        except Exception as e:                                   # pragma: no cover
            errori.append(repr(e))
    th = [threading.Thread(target=lavora, args=(i,)) for i in range(n)]
    [t.start() for t in th]
    [t.join(60) for t in th]
    assert errori == [], errori
    return esiti


def _contatore_401(nuova):
    righe = _sql(nuova, "SELECT conteggio FROM collegamento_limiti WHERE chiave LIKE 'rif401:%%'")
    assert len(righe) == 1, righe                                   # un solo IP in gioco
    return righe[0][0]


@pytest.mark.parametrize("precontrollo", ["attivo", "neutralizzato"])
def test_limite_401_atomico_sul_confine_29_30(amb, chiamate, monkeypatch, precontrollo):
    headers = {"X-Real-IP": IP_EDGE}
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    # contatore a 29 con 29 rifiuti veri, uno alla volta
    for i in range(C.LIMITE_401_IP - 1):
        r = APP.test_client().get("/v1/cifra/ricette", headers=headers)
        assert r.status_code == 401 and r.get_json()["codice"] == "autenticazione_richiesta", i
    assert _contatore_401(amb) == C.LIMITE_401_IP - 1
    if precontrollo == "neutralizzato":
        monkeypatch.setattr(C, "conteggio", lambda *a, **k: 0)

    esiti = _simultanee(SIMULTANEE, headers)

    n401 = sum(1 for s, _c in esiti if s == 401)
    assert n401 == 1, esiti                                         # 29 + 1 = 30, non di più
    assert all(e == (429, "troppi_rifiuti") for e in esiti if e[0] != 401), esiti
    assert len(esiti) == SIMULTANEE and None not in esiti
    assert _contatore_401(amb) == C.LIMITE_401_IP                   # mai oltre 30
    # registro: 30 righe 401 in tutto e una riga 429 per ogni richiesta respinta
    assert _sql(amb, "SELECT count(*) FROM collegamento_accessi WHERE codice = 401")[0][0] == C.LIMITE_401_IP
    assert _sql(amb, "SELECT count(*) FROM collegamento_accessi WHERE codice = 429 "
                     "AND motivo = 'troppi_rifiuti'")[0][0] == SIMULTANEE - 1
    # e dopo: ancora 429 con Retry-After, il contatore resta 30, la rotta non è mai partita
    r = APP.test_client().get("/v1/cifra/ricette", headers=headers)
    assert r.status_code == 429 and int(r.headers["Retry-After"]) >= 1
    assert _contatore_401(amb) == C.LIMITE_401_IP
    assert chiamate == []


def test_limite_401_atomico_anche_con_token_sconosciuti_e_validi_insieme(amb, chiamate):
    """Al confine, richieste simultanee con token sconosciuto (401) e con token valido: i 401
    restano al massimo 30; le richieste col token valido non contano nel limite dei rifiuti
    (passano o, se il preventivo vede già 30, prendono 429 senza eseguire la rotta)."""
    _cid, token = _nuovo_collegamento(amb)
    sconosciuto, _h = C.genera_token()
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    for _ in range(C.LIMITE_401_IP - 1):
        assert APP.test_client().get("/v1/cifra/ricette", headers={"X-Real-IP": IP_EDGE}).status_code == 401
    barriera = threading.Barrier(SIMULTANEE)
    esiti = []

    def lavora(tok):
        client = APP.test_client()
        barriera.wait(timeout=30)
        r = client.get("/v1/cifra/ricette", headers={"X-Real-IP": IP_EDGE, "Authorization": "Bearer " + tok})
        esiti.append((tok == token, r.status_code))
    th = [threading.Thread(target=lavora, args=(token if i % 2 else sconosciuto,)) for i in range(SIMULTANEE)]
    [t.start() for t in th]
    [t.join(60) for t in th]
    assert len(esiti) == SIMULTANEE
    assert sum(1 for _v, s in esiti if s == 401) <= 1
    assert all(s in (200, 429) for valido, s in esiti if valido)
    assert all(s in (401, 429) for valido, s in esiti if not valido)
    assert _contatore_401(amb) <= C.LIMITE_401_IP
    assert len(chiamate) == sum(1 for valido, s in esiti if valido and s == 200)


def test_revoca_blocca_le_successive_ma_non_interrompe_quella_in_corso(amb, monkeypatch):
    cid, token = _nuovo_collegamento(amb)
    dentro, via = threading.Event(), threading.Event()
    eseguite = []

    def vista_lenta(**kw):
        eseguite.append(g.collegamento["id"])
        dentro.set()
        assert via.wait(20)                                   # la rotta resta «in corso»
        return jsonify({"ok": True})
    monkeypatch.setitem(APP.view_functions, "cifra.ricette_per_cifra",
                        C.richiede_collegamento("ricette:leggi")(vista_lenta))
    esito = {}

    def richiesta_in_corso():
        r = APP.test_client().get("/v1/cifra/ricette", headers={"Authorization": "Bearer " + token})
        esito["r"] = (r.status_code, r.get_json())
    t = threading.Thread(target=richiesta_in_corso)
    t.start()
    try:
        assert dentro.wait(20), "la richiesta non è arrivata alla rotta"
        # revoca con l'ordine dei lucchetti di M1 (collegamento, poi token). lock_timeout 1 s:
        # se la richiesta in corso tenesse un lucchetto, qui si avrebbe LockNotAvailable.
        c = amb(); cur = c.cursor()
        cur.execute("SET lock_timeout = '1s'")
        assert [r[0] for r in C.blocca_collegamenti(cur, [cid])] == [cid]
        cur.execute("UPDATE collegamento SET stato = 'revocato', revocato_il = now(), revocato_da = 'titolare', "
                    "motivo = 'prova' WHERE id = %s", (cid,))
        cur.execute("SELECT id FROM collegamento_token WHERE collegamento_id = %s FOR UPDATE", (cid,))
        cur.execute("UPDATE collegamento_token SET revocato_il = now() WHERE collegamento_id = %s "
                    "AND revocato_il IS NULL", (cid,))
        c.commit(); c.close()
        # la richiesta SUCCESSIVA: 401, la rotta non parte
        r2 = APP.test_client().get("/v1/cifra/ricette", headers={"Authorization": "Bearer " + token})
        assert r2.status_code == 401 and r2.get_json()["codice"] == "collegamento_revocato"
        assert eseguite == [cid]
        assert "r" not in esito                               # quella in corso non è stata interrotta
    finally:
        via.set()
        t.join(30)
    assert esito["r"][0] == 200 and esito["r"][1] == {"ok": True}
    righe = _sql(amb, "SELECT esito, codice, motivo FROM collegamento_accessi ORDER BY id")
    assert righe == [("ok", 200, None), ("rifiutato", 401, "collegamento_revocato")]
