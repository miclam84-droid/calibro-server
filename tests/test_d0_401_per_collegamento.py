"""D0 — rifiuti 401 contati per collegamento quando il token è riconosciuto (prima di C1/C2).

Riserva del revisore su #864 (25/12): il limite di 30 rifiuti 401 ogni 15 minuti per IP può
bloccare tutte le attività Cifra, che arrivano dagli stessi IP dei server di Cifra, anche quando
il token di UNA sola attività è semplicemente scaduto o revocato. Distinzione:
  - token assente, malformato o sconosciuto (tentativo alla cieca) → contatore per IP
    (LIMITE_401_IP, come prima: UPSERT atomico, oltre il limite 429 senza incrementare);
  - token riconosciuto (sha256 nel database) ma scaduto, revocato, sostituito, collegamento
    revocato o account non attivo → contatore per collegamento (LIMITE_401_COLLEGAMENTO,
    provvisorio), il contatore per IP non cambia.
Vale nel decoratore (6 rotte) e in rinnova/revoca da Cifra.

Database: Postgres VERO, locale e usa-e-getta (fixture di test_d0_m1_collegamento), schema dal
comando vero. Applicazione vera; decoratore sulle 6 rotte vere (fixture `chiamate`).
"""
import threading

import pytest

import collegamento as C
from app import app as APP

from test_d0_m1_collegamento import (amb, base, chiamate, pg,  # noqa: F401  (fixture)
                                     _chiama, _lontano_dal_bordo, _nuovo_collegamento, _sql)

IP = {"X-Real-IP": "203.0.113.50"}           # lo stesso IP per tutti: i server di Cifra
SIMULTANEE = 24


def _rif401_ip(nuova):
    return _sql(nuova, "SELECT coalesce(sum(conteggio), 0) FROM collegamento_limiti "
                       "WHERE chiave LIKE 'rif401:%%'")[0][0]


def _rif401_coll(nuova, cid):
    r = _sql(nuova, "SELECT conteggio FROM collegamento_limiti WHERE chiave = %s",
             (C.chiave_401_collegamento(cid),))
    return r[0][0] if r else 0


def _revoca_token(nuova, cid):
    _sql(nuova, "UPDATE collegamento_token SET revocato_il = now() WHERE collegamento_id = %s "
                "AND revocato_il IS NULL", (cid,))


def _get(token, percorso="/v1/cifra/ricette"):
    return APP.test_client().get(percorso, headers=dict(IP, Authorization="Bearer " + token))


def _in_thread(funzioni):
    """Le funzioni partono insieme (barriera), ognuna nel suo thread; restituisce gli esiti."""
    barriera = threading.Barrier(len(funzioni))
    esiti, errori = [None] * len(funzioni), []

    def lavora(i):
        try:
            barriera.wait(timeout=30)
            esiti[i] = funzioni[i]()
        except Exception as e:                                   # pragma: no cover
            errori.append(repr(e))
    th = [threading.Thread(target=lavora, args=(i,)) for i in range(len(funzioni))]
    [t.start() for t in th]
    [t.join(60) for t in th]
    assert errori == [], errori
    assert None not in esiti
    return esiti


def test_chiave_del_collegamento_valida_per_il_check_e_cancellata_con_l_account():
    k = C.chiave_401_collegamento(123)
    assert k == "coll:123:rif401"
    import re
    assert re.fullmatch(r"[a-z0-9]{1,12}:[a-z0-9:]{1,80}", k)    # CHECK di collegamento_limiti
    assert k.startswith("coll:%d:" % 123)                         # «coll:%d:%%» di cancellazione_account


def test_token_revocato_che_martella_non_blocca_un_altro_collegamento_dallo_stesso_ip(amb, chiamate):
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    cid_a, tok_a = _nuovo_collegamento(amb, attivita="att-a")
    cid_b, tok_b = _nuovo_collegamento(amb, user_id=2, attivita="att-b")
    _revoca_token(amb, cid_a)
    codici = [_get(tok_a).status_code for _ in range(C.LIMITE_401_COLLEGAMENTO + 10)]
    assert codici[:C.LIMITE_401_COLLEGAMENTO] == [401] * C.LIMITE_401_COLLEGAMENTO
    assert codici[C.LIMITE_401_COLLEGAMENTO:] == [429] * 10
    r = _get(tok_a)
    assert r.get_json()["codice"] == "troppi_rifiuti" and int(r.headers["Retry-After"]) >= 1
    assert _rif401_coll(amb, cid_a) == C.LIMITE_401_COLLEGAMENTO   # mai oltre
    assert _rif401_ip(amb) == 0                                    # l'IP non è stato toccato
    # l'altro collegamento, stesso IP: passa su tutte le rotte di lettura
    for _ in range(5):
        assert _get(tok_b).status_code == 200
    # e un token sconosciuto dallo stesso IP prende il suo 401 (contatore per IP, a 1)
    ignoto, _h = C.genera_token()
    assert _get(ignoto).get_json()["codice"] == "token_sconosciuto"
    assert _rif401_ip(amb) == 1 and _rif401_coll(amb, cid_b) == 0
    assert chiamate == ["cifra.ricette_per_cifra"] * 5


def test_scaduto_sostituito_collegamento_revocato_account_non_attivo_contano_per_collegamento(amb, chiamate):
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    casi = []
    cid, tok = _nuovo_collegamento(amb, attivita="att-s")           # scaduto
    _sql(amb, "UPDATE collegamento_token SET emesso_il = now() - interval '91 days', "
              "scade_il = now() - interval '1 second' WHERE collegamento_id = %s", (cid,))
    casi.append((cid, tok, "token_scaduto"))
    cid, tok = _nuovo_collegamento(amb, attivita="att-x")           # sostituito, grazia finita
    vecchio = _sql(amb, "SELECT id FROM collegamento_token WHERE collegamento_id = %s", (cid,))[0][0]
    c = amb(); C.emetti_token(c.cursor(), cid, sostituisce=vecchio); c.commit(); c.close()
    _sql(amb, "UPDATE collegamento_token SET grazia_fino_al = now() - interval '1 second' WHERE id = %s", (vecchio,))
    casi.append((cid, tok, "token_sostituito"))
    cid, tok = _nuovo_collegamento(amb, attivita="att-r")           # collegamento revocato
    _sql(amb, "UPDATE collegamento SET stato='revocato', revocato_il=now(), revocato_da='admin' WHERE id = %s", (cid,))
    casi.append((cid, tok, "collegamento_revocato"))
    cid, tok = _nuovo_collegamento(amb, user_id=3, attivita="att-d")  # account disattivato
    casi.append((cid, tok, "account_non_attivo"))
    for cid, tok, codice in casi:
        for _ in range(3):
            r = _get(tok)
            assert r.status_code == 401 and r.get_json()["codice"] == codice
        assert _rif401_coll(amb, cid) == 3, codice
    assert _rif401_ip(amb) == 0
    assert chiamate == []


def test_token_sconosciuti_dallo_stesso_ip_oltre_30_danno_429(amb, chiamate):
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    cid, tok = _nuovo_collegamento(amb)
    codici = []
    for i in range(C.LIMITE_401_IP + 5):
        ignoto, _h = C.genera_token()
        codici.append(_get(ignoto).status_code)
    assert codici == [401] * C.LIMITE_401_IP + [429] * 5
    assert _rif401_ip(amb) == C.LIMITE_401_IP                     # non sale oltre il limite
    # malformati e assenti: stesso contatore per IP, già pieno → 429
    assert APP.test_client().get("/v1/cifra/ricette", headers=IP).status_code == 429
    assert _get("mtc1_corto").status_code == 429
    assert _rif401_ip(amb) == C.LIMITE_401_IP
    # comportamento invariato e voluto: oltre il limite per IP il controllo preventivo risponde 429
    # PRIMA di guardare il token (altrimenti il limite non fermerebbe chi indovina)
    assert _get(tok).status_code == 429
    assert _rif401_coll(amb, cid) == 0 and chiamate == []


def test_contatore_per_collegamento_al_confine_29_30_con_thread_veri(amb, chiamate):
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    cid, tok = _nuovo_collegamento(amb)
    _revoca_token(amb, cid)
    for i in range(C.LIMITE_401_COLLEGAMENTO - 1):
        assert _get(tok).status_code == 401, i
    assert _rif401_coll(amb, cid) == C.LIMITE_401_COLLEGAMENTO - 1

    def una():
        r = _get(tok)
        return r.status_code, r.get_json()["codice"]
    esiti = _in_thread([una] * SIMULTANEE)
    assert sum(1 for s, _c in esiti if s == 401) == 1, esiti       # 29 + 1 = 30, non di più
    assert all(e == (429, "troppi_rifiuti") for e in esiti if e[0] != 401), esiti
    assert _rif401_coll(amb, cid) == C.LIMITE_401_COLLEGAMENTO
    assert _rif401_ip(amb) == 0
    assert _sql(amb, "SELECT count(*) FROM collegamento_accessi WHERE codice = 401 AND collegamento_id = %s",
                (cid,))[0][0] == C.LIMITE_401_COLLEGAMENTO
    assert chiamate == []


def test_concorrenza_revocato_che_martella_e_altro_collegamento_valido_stesso_ip(amb, chiamate):
    """Thread veri, stesso IP: 3× il limite di richieste col token revocato di A, insieme a
    richieste col token valido di B. B passa sempre; i 401 di A restano al massimo 30."""
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    cid_a, tok_a = _nuovo_collegamento(amb, attivita="att-a")
    cid_b, tok_b = _nuovo_collegamento(amb, user_id=2, attivita="att-b")
    _revoca_token(amb, cid_a)
    n_a = C.LIMITE_401_COLLEGAMENTO * 3
    funzioni = [lambda: ("a", _get(tok_a).status_code)] * n_a + [lambda: ("b", _get(tok_b).status_code)] * 20
    esiti = []
    for i in range(0, len(funzioni), 22):                          # a ondate (pool di connessioni)
        esiti += _in_thread(funzioni[i:i + 22])
    a = [s for chi, s in esiti if chi == "a"]
    b = [s for chi, s in esiti if chi == "b"]
    assert b == [200] * 20
    assert a.count(401) == C.LIMITE_401_COLLEGAMENTO and a.count(429) == n_a - C.LIMITE_401_COLLEGAMENTO
    assert _rif401_coll(amb, cid_a) == C.LIMITE_401_COLLEGAMENTO and _rif401_ip(amb) == 0
    assert len(chiamate) == 20


def test_nessun_oracolo_nuovo_nelle_risposte(amb, chiamate):
    """Sconosciuto e revocato: stesso stato, stesso testo, stesse chiavi; differisce solo «codice»,
    come già previsto dal disegno (D0 v2 addendum 1: token_revocato, token_scaduto… servono a
    Cifra per scegliere fra rinnovo e nuovo consenso). Il 429 per IP e quello per collegamento
    sono identici (stesso codice, stesso testo, Retry-After)."""
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    cid, tok = _nuovo_collegamento(amb)
    _revoca_token(amb, cid)
    ignoto, _h = C.genera_token()
    r1, r2 = _get(ignoto), _get(tok)
    assert r1.status_code == r2.status_code == 401
    j1, j2 = r1.get_json(), r2.get_json()
    assert set(j1) == set(j2)
    assert {k: v for k, v in j1.items() if k != "codice"} == {k: v for k, v in j2.items() if k != "codice"}
    assert (j1["codice"], j2["codice"]) == ("token_sconosciuto", "token_revocato")
    assert dict(r1.headers).keys() == dict(r2.headers).keys()
    # 429 per collegamento
    for _ in range(C.LIMITE_401_COLLEGAMENTO):
        _get(tok)
    q_coll = _get(tok)
    # 429 per IP
    for _ in range(C.LIMITE_401_IP):
        _get(C.genera_token()[0])
    q_ip = _get(C.genera_token()[0])
    assert q_coll.status_code == q_ip.status_code == 429
    assert q_coll.get_json() == q_ip.get_json()
    assert q_coll.get_json()["codice"] == "troppi_rifiuti"
    assert "Retry-After" in q_coll.headers and "Retry-After" in q_ip.headers


# ═══════════════════ rinnova e revoca da Cifra ═══════════════════

def _post(percorso, token):
    return APP.test_client().post(percorso, headers=dict(IP, Authorization="Bearer " + token))


@pytest.mark.parametrize("percorso", ["/v1/collegamento/rinnova", "/v1/collegamento/revoca"])
def test_rinnova_e_revoca_token_revocato_conta_per_collegamento(amb, percorso):
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    cid_a, tok_a = _nuovo_collegamento(amb, attivita="att-a")
    cid_b, tok_b = _nuovo_collegamento(amb, user_id=2, attivita="att-b")
    _revoca_token(amb, cid_a)
    codici = [_post(percorso, tok_a).status_code for _ in range(C.LIMITE_401_COLLEGAMENTO + 5)]
    assert codici == [401] * C.LIMITE_401_COLLEGAMENTO + [429] * 5
    assert _rif401_coll(amb, cid_a) == C.LIMITE_401_COLLEGAMENTO and _rif401_ip(amb) == 0
    # B, stesso IP: rinnova (200) o revoca (204)
    assert _post(percorso, tok_b).status_code == (200 if percorso.endswith("rinnova") else 204)
    # sconosciuti: per IP, oltre 30 → 429
    esiti = [_post(percorso, C.genera_token()[0]).status_code for _ in range(C.LIMITE_401_IP + 3)]
    assert esiti == [401] * C.LIMITE_401_IP + [429] * 3
    assert _rif401_ip(amb) == C.LIMITE_401_IP


def test_rinnova_contatore_per_collegamento_al_confine_con_thread_veri(amb):
    _lontano_dal_bordo(C.FINESTRA_IP_SECONDI)
    cid, tok = _nuovo_collegamento(amb)
    _revoca_token(amb, cid)
    for _ in range(C.LIMITE_401_COLLEGAMENTO - 1):
        assert _post("/v1/collegamento/rinnova", tok).status_code == 401
    esiti = _in_thread([lambda: _post("/v1/collegamento/rinnova", tok).status_code] * 16)
    assert esiti.count(401) == 1 and esiti.count(429) == 15, esiti
    assert _rif401_coll(amb, cid) == C.LIMITE_401_COLLEGAMENTO and _rif401_ip(amb) == 0
