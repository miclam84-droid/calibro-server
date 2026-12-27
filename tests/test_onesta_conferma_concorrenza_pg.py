"""Revisione interna #870 (27/12) su PostgreSQL VERO (TEST-2, TEST-3): conferma degli allergeni e
salvataggio della carta che si incrociano.

- P2: /salva leggeva le voci senza FOR UPDATE. Se una revoca si committava fra quella lettura e
  l'UPDATE, /salva riscriveva la conferma ritirata. Ora la lettura blocca la riga: chi arriva dopo
  aspetta il commit e legge lo stato nuovo.
- P1: una conferma partita da una scheda che mostra allergeni vecchi, e rimasta in attesa del lock
  mentre un altro salvataggio cambia gli allergeni scritti a mano (stessa impronta), legge lo stato
  nuovo e risponde 409, senza salvare.

L'ordine si forza con i lock di PostgreSQL, non con attese a tempo: una transazione «di blocco»
tiene la riga con SELECT … FOR UPDATE, la richiesta parte in un thread, si aspetta di VEDERLA in
attesa di lock in pg_stat_activity, poi la transazione di blocco scrive e fa commit.
_ensure_menu_table si spegne in questi test: il suo ALTER TABLE a ogni richiesta prende un lock
sulla tabella che oggi serializza tutto per caso e nasconderebbe la corsa (rapporto del revisore).

Cluster usa-e-getta (tests/quaderno_account_ambiente.py); senza PostgreSQL i test si saltano (la
CI non ha PostgreSQL: lì resta la regressione sul testo della query in
tests/test_onesta_carta_conferma.py)."""
import json
import threading
import time

import pytest

import routes.menu_builder as mb
from conferma_carta_aiuto import mostrato
from quaderno_account_ambiente import pg_q, nuovo_db  # noqa: F401
from test_chiedi_token import prepara

TIR = {"nome": "Tiramisù", "prezzo": "6", "ingredienti": ["mascarpone", "uova", "savoiardi", "caffè"]}
PAT = {"nome": "Patate al forno", "prezzo": "4", "ingredienti": ["patate", "olio", "rosmarino"]}
ZUPPA = {"nome": "Zuppa del giorno", "prezzo": "8", "allergeni": [9]}      # sedano, a mano


@pytest.fixture(scope="module")
def amb(pg_q):  # noqa: F811
    nuova, dsn = nuovo_db(pg_q)
    with pytest.MonkeyPatch.context() as mp:
        app, _reg, tok = prepara(mp, nuova, dsn, "http://127.0.0.1")

        def chiudi(c):
            try:
                c.close()
            except Exception:
                pass
        mp.setattr(mb, "_conn", nuova)
        mp.setattr(mb, "_release", chiudi)
        mb._ensure_menu_table()
        c = nuova()
        cur = c.cursor()
        cur.execute("ALTER TABLE menu ADD COLUMN IF NOT EXISTS proprietario TEXT")   # G1, solo qui
        c.commit()
        c.close()
        app.register_blueprint(mb.bp_menu)
        yield {"c": app.test_client(), "tok": tok, "nuova": nuova}


def _h(amb):
    return {"X-Token": amb["tok"]["free"]}


def _crea(amb, voci):
    r = amb["c"].post("/v1/menu/crea", headers=_h(amb),
                      json={"titolo": "T", "lingua": "it", "voci": [dict(v) for v in voci]})
    assert r.status_code == 200, r.get_json()
    return r.get_json()["id"], r.get_json()["allergeni_voci"]


def _conferma(amb, mid, st, conferma=True):
    corpo = {"indice": st["indice"], "impronta": st["impronta"], "conferma": conferma}
    if conferma:
        corpo["mostrato"] = mostrato(st)
    return amb["c"].post(f"/v1/menu/{mid}/allergeni/conferma", headers=_h(amb), json=corpo)


def _voci_db(amb, mid):
    c = amb["nuova"]()
    cur = c.cursor()
    cur.execute("SELECT voci FROM menu WHERE id=%s", (mid,))
    voci = cur.fetchone()[0]
    c.close()
    return voci


def _aspetta_in_attesa_di_lock(amb, prefissi):
    """Testo della query della richiesta ferma su un lock (una delle query che iniziano con
    `prefissi`), oppure None dopo 10 s."""
    oss = amb["nuova"]()
    oss.autocommit = True
    cur = oss.cursor()
    try:
        for _ in range(200):
            cur.execute("SELECT query FROM pg_stat_activity WHERE wait_event_type='Lock' "
                        "AND pid <> pg_backend_pid()")
            for (q,) in cur.fetchall():
                q = " ".join((q or "").split())
                if any(q.startswith(p) for p in prefissi):
                    return q
            time.sleep(0.05)
        return None
    finally:
        oss.close()


def _in_thread(funzione):
    esito = {}

    def corpo():
        r = funzione()
        esito["status"], esito["json"] = r.status_code, r.get_json()
    th = threading.Thread(target=corpo)
    th.start()
    return th, esito


def test_revoca_concorrente_con_salva_non_si_perde(amb, monkeypatch):
    """La revoca si committa mentre /salva è in volo: la conferma ritirata non deve tornare."""
    monkeypatch.setattr(mb, "_ensure_menu_table", lambda: None)
    mid, st = _crea(amb, [TIR, PAT])
    assert _conferma(amb, mid, st[0]).status_code == 200
    voci_editor = amb["c"].get(f"/v1/menu/{mid}", headers=_h(amb)).get_json()["voci"]
    voci_editor[1]["prezzo"] = "5"                       # modifica innocua da salvare

    blocco = amb["nuova"]()
    bc = blocco.cursor()
    bc.execute("SELECT voci FROM menu WHERE id=%s FOR UPDATE", (mid,))   # come la rotta di revoca
    voci_db = bc.fetchone()[0]
    th, esito = _in_thread(lambda: amb["c"].post(f"/v1/menu/{mid}/salva", headers=_h(amb),
                                                  json={"voci": voci_editor}))
    try:
        ferma = _aspetta_in_attesa_di_lock(amb, ("SELECT lingua, voci FROM menu", "UPDATE menu"))
        # la richiesta deve fermarsi sulla LETTURA (prima ci arrivava con le voci già lette e si
        # fermava solo sull'UPDATE)
        assert ferma is not None and ferma.startswith("SELECT lingua, voci FROM menu"), ferma
        assert ferma.endswith("FOR UPDATE"), ferma
        voci_db[0].pop("allergeni_conferma", None)        # effetto della revoca
        bc.execute("UPDATE menu SET voci=%s::jsonb WHERE id=%s", (json.dumps(voci_db), mid))
        blocco.commit()
    finally:
        blocco.rollback()
        blocco.close()
        th.join(15)
    assert esito.get("status") == 200, esito
    voci = _voci_db(amb, mid)
    assert "allergeni_conferma" not in voci[0], "revoca persa: la conferma ritirata è tornata"
    assert voci[1]["prezzo"] == "5"                       # il salvataggio è passato
    assert amb["c"].get(f"/v1/menu/{mid}", headers=_h(amb)).get_json()["allergeni_voci"][0][
        "confermata"] is False


def test_revoca_dalla_rotta_aspetta_il_lock_e_vince(amb, monkeypatch):
    """La rotta vera di revoca, mentre un'altra transazione tiene la riga: si ferma sulla lettura
    FOR UPDATE, poi legge e ritira; alla fine la conferma non c'è (guardia: la rotta di conferma
    aveva già il lock, resta così)."""
    monkeypatch.setattr(mb, "_ensure_menu_table", lambda: None)
    mid, st = _crea(amb, [TIR, PAT])
    assert _conferma(amb, mid, st[0]).status_code == 200
    stato = amb["c"].get(f"/v1/menu/{mid}", headers=_h(amb)).get_json()["allergeni_voci"][0]
    blocco = amb["nuova"]()
    bc = blocco.cursor()
    bc.execute("SELECT voci FROM menu WHERE id=%s FOR UPDATE", (mid,))
    th, esito = _in_thread(lambda: _conferma(amb, mid, stato, conferma=False))
    try:
        ferma = _aspetta_in_attesa_di_lock(amb, ("SELECT lingua, voci FROM menu",))
        assert ferma is not None and ferma.endswith("FOR UPDATE"), ferma
        blocco.commit()                                   # nessuna modifica: libera la riga
    finally:
        blocco.rollback()
        blocco.close()
        th.join(15)
    assert esito.get("status") == 200, esito
    assert "allergeni_conferma" not in _voci_db(amb, mid)[0]


def test_conferma_in_attesa_vede_gli_allergeni_nuovi_e_da_409(amb, monkeypatch):
    """P1 sotto concorrenza: la scheda 1 conferma la zuppa con sedano; intanto un salvataggio
    (scheda 2) tiene la riga e cambia gli allergeni a mano in glutine + latte, stessa impronta.
    La conferma aspetta il lock, legge lo stato nuovo e risponde 409, senza salvare."""
    monkeypatch.setattr(mb, "_ensure_menu_table", lambda: None)
    mid, st = _crea(amb, [ZUPPA])
    visto = st[0]
    assert [a["id"] for a in visto["certi"]] == [9]
    # le voci come le salverebbe la scheda 2 (stessa analisi di /salva)
    nuove = [dict(ZUPPA, allergeni=[1, 7])]
    mb._analizza_voci_allergeni(nuove, "it", _voci_db(amb, mid))
    assert nuove[0]["allergeni_impronta"] == visto["impronta"]

    blocco = amb["nuova"]()
    bc = blocco.cursor()
    bc.execute("SELECT voci FROM menu WHERE id=%s FOR UPDATE", (mid,))
    th, esito = _in_thread(lambda: _conferma(amb, mid, visto))
    try:
        ferma = _aspetta_in_attesa_di_lock(amb, ("SELECT lingua, voci FROM menu",))
        assert ferma is not None, "la conferma non si è fermata sul lock della riga"
        bc.execute("UPDATE menu SET voci=%s::jsonb WHERE id=%s", (json.dumps(nuove), mid))
        blocco.commit()
    finally:
        blocco.rollback()
        blocco.close()
        th.join(15)
    assert esito.get("status") == 409, esito
    assert esito["json"]["codice"] == "allergeni_cambiati"
    voci = _voci_db(amb, mid)
    assert voci[0]["allergeni"] == [1, 7] and "allergeni_conferma" not in voci[0]
    html = amb["c"].get(f"/carta/{mid}?template=essenziale").get_data(as_text=True)
    assert "confermati piatto per piatto" not in html and '<sup class="al">' not in html
    assert 'class="in-verifica"' in html
