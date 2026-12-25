"""Audit design 19/12 — due funzioni VERE estratte dai template ed eseguite con node.

1. /lab/<ingrediente>, «Se non viene»: prima `eTxt.slice(0,220)` tagliava a metà parola;
   dopo tagliaParola() taglia a fine frase o a fine parola con «…».
2. /scienza/<slug>: prima «Cosa sapere» ripeteva il primo paragrafo de «Il principio»
   (20 schede su 25 di un campione); dopo cosaSapereRipete() la fa saltare quando lo ripete.
   Il confronto è solo nel template: il dato non cambia."""
from js_funzioni import esegui, estrai_funzione, leggi

LUNGO = ("Se il sugo resta acquoso alza la fiamma e lascia evaporare senza coperchio, poi "
         "assaggia e correggi di sale solo alla fine perche riducendo la sapidita sale "
         "parecchio e un sugo giusto a meta cottura diventa salato quando e pronto in tavola")


def _lab():
    return estrai_funzione(leggi("templates/lab-esperimento.html"), "function tagliaParola(") + ";\n"


def _scienza():
    return estrai_funzione(leggi("templates/scienza.html"), "function cosaSapereRipete(") + ";\n"


def test_lab_taglia_a_fine_parola():
    e = esegui(_lab(), "esito({c: tagliaParola(%r, 220), corto: tagliaParola('Ciao.', 220)});" % LUNGO, {})
    c = e["c"]
    assert len(c) <= 220 and c.endswith("…"), c
    ultima = c.rstrip("…").split()[-1]
    assert ultima in LUNGO.split(), ultima
    assert e["corto"] == "Ciao."


def test_lab_preferisce_fine_frase():
    t = "Prima frase abbastanza lunga da contare. Seconda frase che non entra nel limite di sicuro."
    e = esegui(_lab(), "esito({c: tagliaParola(%r, 60)});" % t, {})
    assert e["c"] == "Prima frase abbastanza lunga da contare."


def test_lab_usa_tagliaparola_al_posto_di_slice():
    t = leggi("templates/lab-esperimento.html")
    assert "eTxt.slice(0,220)" not in t
    assert "tagliaParola(eTxt,220)" in t


PRINC = ("Il sale sciolto nell'acqua abbassa il punto di congelamento: le particelle disciolte "
         "ostacolano la formazione del ghiaccio.\nSecondo paragrafo diverso.")


def test_scienza_cosa_sapere_uguale_al_principio_si_toglie():
    corpo = """esito({
      uguale: cosaSapereRipete(%(c1)r, %(p)r),
      troncato: cosaSapereRipete(%(c2)r, %(p)r),
      spazi: cosaSapereRipete(%(c3)r, %(p)r),
      diverso: cosaSapereRipete('La crioscopia spiega perche il gelato resta morbido.', %(p)r),
      vuoto: cosaSapereRipete('', %(p)r),
      senza_principio: cosaSapereRipete('Testo qualunque.', '')
    });""" % {"p": PRINC,
              "c1": "Il sale sciolto nell'acqua abbassa il punto di congelamento: le particelle disciolte ostacolano la formazione del ghiaccio.",
              "c2": "Il sale sciolto nell'acqua abbassa il punto di congelamento: le particelle…",
              "c3": "Il sale  sciolto\nnell'acqua abbassa il punto di congelamento: le particelle disciolte"}
    e = esegui(_scienza(), corpo, {})
    assert e == {"uguale": True, "troncato": True, "spazi": True, "diverso": False,
                 "vuoto": False, "senza_principio": False}, e


def test_scienza_la_sezione_passa_dal_controllo():
    t = leggi("templates/scienza.html")
    assert "cosaSapereRipete(d.cosa_sapere, L(d.principio))" in t
