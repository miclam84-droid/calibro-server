"""Contenimento della shelf life nel browser (revisore 19/12, stessa regola della PR #794 lato server).
Il modulo Pro «Shelf life» (templates/index.html) usava calcShelfLife() in static/matter.js:
un punteggio arrivava fino a «~180 giorni · stabile» in colore positivo, anche con Aw e pH vuoti,
e lo 0 °C diventava 4 °C. Ora: nessuna durata in giorni, nessun colore positivo, «non valutabile»,
lo 0 resta 0, avvertenza sempre visibile, testi in it/en/es.
Funzione VERA estratta dal file e testi VERI (_strings), eseguiti con node e un DOM finto."""
import re

import pytest

from js_funzioni import esegui, estrai_funzione, leggi

JS = leggi("static/matter.js")
HTML = leggi("templates/index.html")


def _codice(lang):
    return ("let _lang = %r;\n" % lang
            + estrai_funzione(JS, "const _strings = {") + ";\n"
            + estrai_funzione(JS, "function _t(") + "\n"
            + estrai_funzione(JS, "function calcShelfLife("))


def _calcola(aw, ph, t, lang="it"):
    corpo = """
document.getElementById('sic-aw').value = %r;
document.getElementById('sic-ph').value = %r;
document.getElementById('sic-temp').value = %r;
calcShelfLife();
esito({out: document.getElementById('sic-shelf-out').innerHTML});
""" % (aw, ph, t)
    return esegui(_codice(lang), corpo, {"status": 200, "corpo": {}})["out"]


def _testo(html):
    return re.sub(r"<[^>]+>", " ", html)


def _nessuna_durata_ne_verde(out):
    testo = _testo(out).lower()
    assert "giorn" not in testo and "days" not in testo and "días" not in testo, out
    assert not re.search(r"~\s*\d", testo), out
    assert "stabile" not in testo and "stable" not in testo, out
    assert "var(--s700)" not in out, out      # il colore «positivo» del vecchio punteggio


def test_campi_vuoti_non_valutabile_servono_misure():
    out = _calcola("", "", "")
    _nessuna_durata_ne_verde(out)
    t = _testo(out)
    assert "Non valutabile" in t
    assert "servono misure e una valutazione HACCP" in t


def test_aw_084_ph_45_frigo_niente_180_giorni():
    out = _calcola("0.84", "4.5", "4")
    _nessuna_durata_ne_verde(out)
    t = _testo(out)
    assert "Non valutabile" in t
    assert "180" not in t
    # i valori inseriti restano visibili (come nella rotta server di #794)
    assert "0,84" in t and "4,5" in t and "4 °C" in t


def test_temperatura_zero_resta_zero():
    out = _calcola("0.92", "4.5", "0")
    _nessuna_durata_ne_verde(out)
    t = _testo(out)
    assert "0 °C" in t
    assert "4 °C" not in t


def test_fascia_4_60_segnalata_solo_come_confronto():
    out = _calcola("0.92", "4.5", "20")
    _nessuna_durata_ne_verde(out)
    assert "4–60 °C" in _testo(out)
    assert "4–60 °C" not in _testo(_calcola("0.92", "4.5", "2"))


def test_un_solo_campo_vuoto_conta_come_dato_mancante():
    out = _calcola("0.84", "", "4")
    _nessuna_durata_ne_verde(out)
    assert "servono misure e una valutazione HACCP" in _testo(out)


@pytest.mark.parametrize("lang,attesi", [
    ("en", ["Not assessable", "measurements and a HACCP assessment are needed"]),
    ("es", ["No evaluable", "se necesitan mediciones y una evaluación HACCP"]),
])
def test_testi_tradotti(lang, attesi):
    out = _calcola("", "", "", lang)
    _nessuna_durata_ne_verde(out)
    for a in attesi:
        assert a in _testo(out)
    assert "Non valutabile" not in _testo(out)
    assert "4 °C" not in _testo(_calcola("0.92", "4.5", "0", lang))


def test_funzione_senza_tabella_giorni_ne_temperatura_inventata():
    f = estrai_funzione(JS, "function calcShelfLife(")
    assert "180" not in f
    assert "||4" not in f.replace(" ", "")


def test_avvertenza_sempre_visibile_e_campi_non_precompilati():
    m = re.search(r'id="ct-sic-shelf-disc">([^<]*)<', HTML)
    assert m, "paragrafo dell'avvertenza mancante"
    assert "piano HACCP" in m.group(1)
    for campo in ("sic-aw", "sic-ph", "sic-temp"):
        tag = re.search(r'<input[^>]*id="%s"[^>]*>' % campo, HTML).group(0)
        assert not re.search(r'\bvalue="[^"]+"', tag), tag   # nessun valore inventato di partenza
    # applicaStringheUI usa l'avvertenza in tutte le lingue (in inglese anche la nota UK)
    assert "_lang==='en' ? _t('ct_sic_disc_uk') : _t('ct_sic_shelf_disc')" not in JS
    corpo = esegui(_codice("it"), "esito({it:(_strings.it.ct_sic_shelf_disc), en:_strings.en.ct_sic_shelf_disc,"
                   " es:_strings.es.ct_sic_shelf_disc});", {"status": 200, "corpo": {}})
    assert "HACCP" in corpo["it"] and "HACCP" in corpo["en"] and "HACCP" in corpo["es"]
    assert corpo["it"] == m.group(1).strip()
