"""Le 4 riserve non bloccanti del revisore sulla PR #857 (D0 M2), 25/12.

1. L'id «richiesta» che passa dal browser: opaco, monouso, scade, legato all'account che conferma,
   e da solo non completa niente (servono sessione + CSRF per confermare, segreto client +
   verifier PKCE per scambiare). Correzione: Matter propone il link col FRAMMENTO (#richiesta=),
   che il browser non manda al server (non finisce nei log).
2. Avviso dopo il reset della password anche sul server (collegamento_avviso_reset).
3. Registro accessi restituito dall'API sempre limitato; pulizia a 180 giorni con un comando
   manuale (`flask pulisci-registro-collegamento`), non pianificato.
4. Revoca totale contro rinnovo concorrente passando dalla pagina: tests/test_d0_m2_riserve_playwright.py.

Applicazione VERA, Postgres VERO usa e getta, ambiente e aiutanti di tests/test_d0_m2_collegamento.py.
"""
import re

import pytest

import collegamento as C
from app import app as APP

from test_cancella_account import pg  # noqa: F401  (fixture)
from test_d0_m2_collegamento import (base, amb, _sql, _uno, _cl, _ip, _avvia, _bearer, _dettagli,  # noqa: F401
                                     _conferma, _scambia, _flusso, _rinnova, SEG, S1, S2)


# ═══════════════════ riserva 1: l'id «richiesta» ═══════════════════

def test_r1_id_opaco_256_bit_solo_impronta_in_database_e_link_col_frammento(amb):
    ids = set()
    for i in range(5):
        r, _v = _avvia(attivita="att-%d" % i)
        rid = r.get_json()["richiesta_id"]
        assert re.fullmatch(r"[A-Za-z0-9_-]{43}", rid)                     # 32 byte casuali, base64url
        assert r.get_json()["pagina"] == "/collega#richiesta=" + rid       # frammento: mai al server
        assert "?" not in r.get_json()["pagina"]
        ids.add(rid)
    assert len(ids) == 5
    testo = repr(_sql(amb, "SELECT * FROM collegamento_richiesta"))
    assert not any(rid in testo for rid in ids)                            # in database solo lo sha256
    assert sorted(r[0] for r in _sql(amb, "SELECT id_sha256 FROM collegamento_richiesta")) == sorted(
        C.sha256_hex(x) for x in ids)


def test_r1_da_solo_l_id_non_completa_niente(amb):
    r, v = _avvia()
    rid = r.get_json()["richiesta_id"]
    det = _dettagli(rid).get_json()
    # senza sessione: né il testo né la conferma
    assert _cl().post("/v1/collegamento/richiesta", json={"richiesta": rid}).status_code == 401
    assert _cl().post("/v1/collegamento/conferma", json={"richiesta": rid, "versione_testo": det["versione_testo"],
                                                         "impronta": det["impronta"], "lingua": "it"},
                      headers={"X-CSRF-Token": det["csrf"]}).status_code == 401
    # con la sessione ma senza il CSRF (legato a richiesta + account + sessione): 403
    assert _conferma(rid, det, csrf="").status_code == 403
    assert _conferma(rid, det, sess=S2, csrf=det["csrf"]).status_code == 403   # CSRF di un'altra sessione
    # non confermata: lo scambio non dà token, nemmeno con segreto e verifier giusti
    assert _scambia(rid, v).status_code == 400
    assert _uno(amb, "SELECT count(*) FROM collegamento_token") == 0
    # confermata: senza segreto client o con un verifier sbagliato nessun token
    assert _conferma(rid, det).status_code == 200
    assert _scambia(rid, v, segreto="sbagliato-" + "x" * 40).status_code == 401
    assert _scambia(rid, "v" * 43).status_code == 401                         # verifier sbagliato: brucia
    assert _scambia(rid, v).status_code == 400                                # ormai usata
    assert _uno(amb, "SELECT count(*) FROM collegamento_token") == 0


def test_r1_monouso_e_scade(amb):
    cid, _tok = _flusso()
    rid_usata = _sql(amb, "SELECT id_sha256 FROM collegamento_richiesta WHERE collegamento_id = %s", (cid,))
    assert len(rid_usata) == 1
    # una richiesta già confermata non si riapre e non si riconferma
    r, v = _avvia(attivita="att-2")
    rid = r.get_json()["richiesta_id"]
    det = _dettagli(rid).get_json()
    assert _conferma(rid, det).status_code == 200
    assert _dettagli(rid).status_code == 400
    assert _conferma(rid, det).status_code == 400
    assert _scambia(rid, v).status_code == 200
    assert _scambia(rid, v).status_code == 400                                # il token si consegna una volta
    # scaduta: niente testo, niente conferma, niente scambio
    r, v = _avvia(attivita="att-3")
    rid = r.get_json()["richiesta_id"]
    det = _dettagli(rid).get_json()
    _sql(amb, "UPDATE collegamento_richiesta SET creata_il = now() - INTERVAL '1 hour', "
              "scade_il = now() - INTERVAL '1 second' WHERE id_sha256 = %s", (C.sha256_hex(rid),))
    assert _dettagli(rid).status_code == 400
    assert _conferma(rid, det).status_code == 400
    assert _scambia(rid, v).status_code == 400


def test_r1_legata_all_account_che_conferma(amb):
    r, v = _avvia()
    rid = r.get_json()["richiesta_id"]
    det1 = _dettagli(rid, S1).get_json()
    det2 = _dettagli(rid, S2).get_json()                                      # prima della conferma: ognuno il suo CSRF
    assert det1["csrf"] != det2["csrf"]
    assert _conferma(rid, det1, S1).status_code == 200
    assert _sql(amb, "SELECT confermata_da FROM collegamento_richiesta WHERE id_sha256 = %s",
                (C.sha256_hex(rid),)) == [(1,)]
    assert _conferma(rid, det2, S2).status_code == 400                        # un altro account non può più
    assert _dettagli(rid, S2).status_code == 400
    s = _scambia(rid, v)
    assert s.status_code == 200
    assert _sql(amb, "SELECT user_id FROM collegamento WHERE id = %s", (s.get_json()["collegamento_id"],)) == [(1,)]


# ═══════════════════ riserva 2: avviso dopo il reset, sul server ═══════════════════

def _reset(nuova, email):
    """Il passo 2 VERO del reset (/v1/auth/reset-conferma) con un link valido per `email`."""
    import secrets as _s
    tok = _s.token_urlsafe(16)
    _sql(nuova, "CREATE TABLE IF NOT EXISTS reset_token (token TEXT PRIMARY KEY, email TEXT, "
                "scade TIMESTAMPTZ, usato BOOLEAN DEFAULT FALSE)")
    _sql(nuova, "INSERT INTO reset_token (token, email, scade) VALUES (%s, %s, now() + INTERVAL '1 hour')",
         (tok, email))
    return _cl().post("/v1/auth/reset-conferma", json={"token": tok, "password": "nuova-password-456"})


@pytest.fixture
def con_reset(amb):
    _sql(amb, "DROP TABLE IF EXISTS reset_token")
    return amb


def test_r2_reset_con_collegamenti_lascia_l_avviso_sul_server(con_reset):
    amb = con_reset
    _flusso(S1)
    assert _reset(amb, "uno@example.com").status_code == 200
    assert _reset(amb, "due@example.com").status_code == 200                       # senza collegamenti: niente avviso
    assert _sql(amb, "SELECT user_id FROM collegamento_avviso_reset") == [(1,)]
    # il reset cancella le sessioni: si rientra (un altro dispositivo) con una sessione nuova
    _sql(amb, "INSERT INTO sessioni (token, user_id) VALUES ('sessione-nuova-altro-dispositivo-1234', 1)")
    j = _cl().get("/v1/account/collegamenti", headers=_bearer("sessione-nuova-altro-dispositivo-1234")).get_json()
    assert j["avviso_reset"] and j["avviso_reset"]["dal"]
    assert [c["stato"] for c in j["collegamenti"]] == ["attivo"]              # il reset NON revoca (Q3)
    # aperta la pagina Sicurezza (POST visto): sparisce per tutti i dispositivi
    r = _cl().post("/v1/account/avviso-reset/visto", json={},
                   headers=_bearer("sessione-nuova-altro-dispositivo-1234"))
    assert r.status_code == 200 and r.get_json() == {"ok": True, "tolto": True}
    assert _cl().get("/v1/account/collegamenti",
                     headers=_bearer("sessione-nuova-altro-dispositivo-1234")).get_json()["avviso_reset"] is None


def test_r2_visto_solo_con_sessione_e_solo_il_proprio_revoca_totale_lo_toglie(con_reset):
    amb = con_reset
    _flusso(S1)
    _flusso(S2, attivita="att-2")
    _sql(amb, "INSERT INTO collegamento_avviso_reset (user_id) VALUES (1), (2)")
    assert _cl().post("/v1/account/avviso-reset/visto", json={}).status_code == 401
    assert _cl().post("/v1/account/avviso-reset/visto", json={}, headers=dict(
        _bearer(S1), Origin="https://altro.example")).status_code == 403
    assert _cl().post("/v1/account/collegamenti/revoca-tutti", json={}, headers=_bearer(S2)).status_code == 200
    assert _sql(amb, "SELECT user_id FROM collegamento_avviso_reset") == [(1,)]   # quello di 1 resta


def test_r2_reset_senza_tabelle_del_collegamento_va_avanti(con_reset, monkeypatch):
    amb = con_reset
    _sql(amb, "ALTER TABLE collegamento_avviso_reset RENAME TO avviso_via")
    try:
        assert _reset(amb, "uno@example.com").status_code == 200
        assert _uno(amb, "SELECT usato FROM reset_token WHERE email = 'uno@example.com'") is True
    finally:
        _sql(amb, "ALTER TABLE avviso_via RENAME TO collegamento_avviso_reset")


def test_r2_cancellazione_account_toglie_l_avviso():
    import cancellazione_account as CA
    assert "collegamento_avviso_reset" in CA.TABELLE_COLLEGAMENTO
    assert "collegamento_avviso_reset" in CA.ELENCO_DECISIONI


# ═══════════════════ riserva 3: registro limitato, pulizia manuale ═══════════════════

def test_r3_registro_restituito_al_massimo_20_per_collegamento_i_piu_recenti(amb):
    from routes import collegamento_rotte as R
    cid, _t = _flusso()
    _sql(amb, "INSERT INTO collegamento_accessi (ts, categoria, collegamento_id, meccanismo, esito, codice, motivo) "
              "SELECT now() - make_interval(secs => g), 'servizio_cifra', %s, 'token', 'ok', 200, "
              "'prova' FROM generate_series(1, 300) g", (cid,))
    j = _cl().get("/v1/account/collegamenti", headers=_bearer(S1)).get_json()
    acc = j["collegamenti"][0]["accessi"]
    assert len(acc) == R.MAX_ACCESSI_PER_COLLEGAMENTO == 20
    assert acc == sorted(acc, key=lambda a: a["ts"], reverse=True)            # i più recenti per primi
    assert j["limiti"] == {"collegamenti": 50, "accessi_per_collegamento": 20}


def test_r3_al_massimo_50_collegamenti(amb):
    _sql(amb, "INSERT INTO collegamento (user_id, cifra_conto_id, cifra_attivita_id, etichetta_attivita, "
              "etichetta_conto, ambiti, versione_ambiti, versione_testo, lingua, impronta_testo, stato, revocato_il, "
              "account_ref, etichetta_account, tipo_consenso) "
              "SELECT 1, 'c', 'a' || g, 'Bar', 'Conto', ARRAY['ricette:leggi'], 'ambiti-v1', 't', 'it', %s, "
              "'revocato', now(), %s, 'un•••@example.com', 'ordinario' FROM generate_series(1, 80) g",
              ("a" * 64, "r1." + "a" * 32))
    j = _cl().get("/v1/account/collegamenti", headers=_bearer(S1)).get_json()
    assert len(j["collegamenti"]) == 50


def test_r3_comando_di_pulizia_prova_poi_vero_non_pianificato(amb):
    cid, _t = _flusso()
    _sql(amb, "INSERT INTO collegamento_accessi (ts, categoria, collegamento_id, meccanismo, esito) VALUES "
              "(now() - INTERVAL '181 days', 'servizio_cifra', %s, 'token', 'ok'), "
              "(now() - INTERVAL '200 days', 'servizio_cifra', %s, 'token', 'ok'), "
              "(now() - INTERVAL '179 days', 'servizio_cifra', %s, 'token', 'ok')", (cid, cid, cid))
    prima = _uno(amb, "SELECT count(*) FROM collegamento_accessi")
    r = APP.test_cli_runner().invoke(args=["pulisci-registro-collegamento", "--prova"])
    assert r.exit_code == 0 and "da cancellare 2 righe" in r.output and "Nessuna modifica" in r.output
    assert _uno(amb, "SELECT count(*) FROM collegamento_accessi") == prima
    r = APP.test_cli_runner().invoke(args=["pulisci-registro-collegamento"])
    assert r.exit_code == 0 and "cancellate 2 righe" in r.output
    assert _uno(amb, "SELECT count(*) FROM collegamento_accessi") == prima - 2
    assert _uno(amb, "SELECT count(*) FROM collegamento_accessi WHERE ts < now() - INTERVAL '180 days'") == 0
    # nessun cron, nessuna pianificazione: il comando non è chiamato da nessuna rotta o file di avvio
    import pathlib
    radice = pathlib.Path(__file__).resolve().parent.parent
    for p in [*radice.glob("routes/*.py"), radice / "Procfile", radice / "gunicorn.conf.py", radice / "nixpacks.toml"]:
        testo = "\n".join(r for r in p.read_text(errors="ignore").splitlines() if not r.lstrip().startswith("#"))
        assert "pulisci_registro(" not in testo and "pulisci-registro-collegamento" not in testo, p.name
