"""PR planner (revisore 14/12): CAL01 cottura dal prodotto, CAL03 parte logica (orari, durata chiesta)."""
from datetime import datetime
import motore_panificazione as P

F = "%d/%m %H:%M"


def _tl(r):
    return [(datetime.strptime("2026/" + t["ora"], "%Y/" + F), t["fase"]) for t in r["timeline"]]


def _prog(**k):
    base = dict(tipo="pizza_napoletana", n_panetti=6, peso_panetto=280, metodo="diretto", idratazione=None,
                temp_ambiente=22, temp_farina=20, ore_lievitazione=8, ora_sfornata="20:00", adesso="2026-12-14T10:00")
    base.update(k)
    return P.progetta(**base)


def test_cottura_dalla_dichiarazione_del_prodotto():
    attesi = {"pizza_napoletana": 2, "pizza_teglia": 18, "pane": 45, "focaccia": 23}
    for tipo, minuti in attesi.items():
        tl = _tl(_prog(tipo=tipo))
        inforna = [t for t, f in tl if f == "INFORNA"][0]; sforna = tl[-1][0]
        assert (sforna - inforna).total_seconds() / 60 == minuti, tipo


def test_durata_chiesta_rispettata_impasto_diretto():
    for ore in (2, 4, 7, 8, 10):
        tl = _tl(_prog(ore_lievitazione=ore))
        inforna = [t for t, f in tl if f == "INFORNA"][0]
        assert abs((inforna - tl[0][0]).total_seconds() / 3600 - ore) < 0.02, ore


def test_ripartizione_predefinita_dichiarata_e_invariata_sopra_7_ore():
    r = _prog(ore_lievitazione=8)
    assert P._ripartizione("diretto", 8) == (5.0, 3.0)          # come prima
    assert "predefinita" in r["ripartizione"] and "non una regola" in r["ripartizione"]
    ap, pu = P._ripartizione("diretto", 2)
    assert abs(ap + pu - 2) < 1e-9 and abs(ap / pu - 2.5) < 1e-9  # 5:2 in proporzione


def test_mai_una_tabella_nel_passato():
    r = _prog(ore_lievitazione=8, adesso="2026-12-14T19:00")
    tl = _tl(r)
    assert tl[0][0] >= datetime(2026, 12, 14, 19, 0)
    assert r["sfornata"] == "15/12 20:00" and "domani" in r["avviso_orario"]
    r2 = _prog(ore_lievitazione=8, adesso="2026-12-14T10:00")
    assert r2["avviso_orario"] is None and r2["sfornata"] == "14/12 20:00"


def test_biga_e_poolish_durate_invariate():
    for met, ore_tot in (("biga", 24.75), ("poolish", 22.75)):
        tl = _tl(_prog(tipo="pane", metodo=met, adesso="2026-12-13T10:00"))
        assert abs((tl[-1][0] - tl[0][0]).total_seconds() / 3600 - ore_tot) < 0.02, met


def test_senza_ora_della_pagina_usa_roma_non_utc(monkeypatch):
    from zoneinfo import ZoneInfo
    ora = P._adesso(None)
    roma = datetime.now(ZoneInfo("Europe/Rome")).replace(tzinfo=None)
    assert abs((ora - roma).total_seconds()) < 5


def test_ora_sfornata_non_valida_torna_alle_20():
    assert _prog(ora_sfornata="25:99", ore_lievitazione=2)["sfornata"].endswith("20:00")


def test_mezzanotte_la_sfornata_e_la_prossima_volta_di_quell_ora():
    # alle 23:30 del 31/12 "10:00" e' domattina, raggiungibile: nessun avviso, data giusta a cavallo d'anno
    r = _prog(adesso="2026-12-31T23:30", ora_sfornata="10:00", ore_lievitazione=8)
    assert r["sfornata"] == "01/01 10:00" and r["avviso_orario"] is None
    # alle 23:50 "08:00" con 2 h: domattina, raggiungibile
    r = _prog(adesso="2026-12-14T23:50", ora_sfornata="08:00", ore_lievitazione=2)
    assert r["sfornata"] == "15/12 08:00" and r["avviso_orario"] is None


def test_mezzanotte_avviso_riferito_alla_sfornata_di_stanotte():
    # alle 23:50 "00:30" con 2 h: stanotte non si fa (bisognava partire alle 22:28) -> il 16/12
    r = _prog(adesso="2026-12-14T23:50", ora_sfornata="00:30", ore_lievitazione=2)
    assert r["sfornata"] == "16/12 00:30"
    assert r["avviso_orario"].startswith("Per sfornare domani alle 00:30 avresti dovuto cominciare alle 22:28")
    # alle 00:05 la stessa richiesta e' "oggi alle 00:30"
    r = _prog(adesso="2026-12-15T00:05", ora_sfornata="00:30", ore_lievitazione=2)
    assert r["avviso_orario"].startswith("Per sfornare oggi alle 00:30 avresti dovuto cominciare ieri alle 22:28")
