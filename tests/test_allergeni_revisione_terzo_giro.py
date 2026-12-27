"""Allergeni — condizioni del revisore 19/12, terzo giro (PR #797, approvazione condizionata).

Decisione: i «possibili» RESTANO visibili sulla carta pubblica, ma la distinzione grafica e
semantica deve essere inequivocabile:
  «Allergeni presenti» = informazione certa dagli ingredienti;
  «Da verificare»      = possibile presenza, da controllare su etichetta o ricetta effettiva.
Non due elenchi graficamente equivalenti; un possibile non va letto come presenza accertata, né
l'assenza dai certi come garanzia di assenza.

Condizioni:
1. motivi e avvertenze dei singoli ingredienti in inglese e spagnolo (non solo il disclaimer);
2. menu preesistenti: la limitazione ai nuovi menu va dichiarata (avviso al ristoratore);
3. allergeni inseriti a mano: la sezione «Da verificare» non è una verifica completa del piatto,
   gli allergeni sono dichiarati dal ristoratore (it/en/es).

Nessun DB vero, nessuna rete, nessuna AI.
"""
import pathlib
import re

import pytest
from flask import Flask

import db
import routes.allergeni as al
from routes.allergeni import analizza_allergeni, bp_allergeni
from test_allergeni_certi_possibili import _DBRicetta
from test_g1_menu_proprietario import DISP_A, FakeDB, _crea_app
from conferma_carta_aiuto import conferma_tutte

RADICE = pathlib.Path(__file__).resolve().parent.parent

# parole che in un testo inglese/spagnolo tradiscono un motivo rimasto in italiano
# (il termine citato tra «» è la parola del ristoratore e resta com'è: non conta)
_RE_ITALIANO = re.compile(r"\b(?:verificare|contiene|contengono|etichetta|spesso|di solito|alcune|"
                          r"molti|molte|ricetta|marca|nocciol\w*|mandorl\w*|frumento|ingrediente non|"
                          r"prodotto composto|solo il nome|termine ambiguo|Possibile, da verificare|"
                          r"Informazione insufficiente|Contiene solfiti)\b", re.I)


class _Italiano:
    @staticmethod
    def search(testo):
        return _RE_ITALIANO.search(re.sub(r"«[^»]*»", "", testo or ""))


_ITALIANO = _Italiano()


@pytest.fixture
def client():
    app = Flask(__name__)
    app.register_blueprint(bp_allergeni)
    app.config["TESTING"] = True
    return app.test_client()


VOCI = [
    {"nome": "Crêpe alla Nutella", "prezzo": "6", "ingredienti": ["farina", "latte", "uova", "nutella"]},
    {"nome": "Semifreddo agli amaretti", "prezzo": "7", "ingredienti": ["amaretti", "panna"]},
    {"nome": "Spaghetti alle vongole", "prezzo": "14"},
]
# un piatto con allergeni inseriti a mano dal ristoratore (nessuna deduzione)
VOCE_MANUALE = {"nome": "Torta della casa", "prezzo": "5", "ingredienti": ["torrone", "farina"],
                "allergeni": [1, 3]}


@pytest.fixture
def menu(monkeypatch):
    fdb = FakeDB()
    cli = _crea_app(monkeypatch, fdb)

    def crea(lingua="it", voci=VOCI):
        r = cli.post("/v1/menu/crea", json={"titolo": "Carta", "voci": voci, "lingua": lingua},
                     headers=DISP_A)
        assert r.status_code == 200, r.get_json()
        mid = r.get_json()["id"]
        # PR onesta-utente: qui si prova la resa di una carta CONFERMATA dal ristoratore
        conferma_tutte(cli, mid, DISP_A)
        return mid, fdb.righe[mid]["voci"]
    return cli, crea, fdb


def _sezione_verifica(html):
    j = html.index('class="foot-verifica"')
    return html[j:html.index("<!--/verifica-->", j)]


def _legenda(html):
    i = html.index('class="foot"')
    return html[i:html.index("</div></div>", i)]


# ═════════ 0. distinzione grafica e semantica (carta web, PDF di riserva, scheda) ═════════

# PR onesta-utente: non più «Informazione certa», ma dichiarati e confermati dal ristoratore
LEGENDA = {"it": ("Allergeni presenti", "Allergeni dichiarati dal ristoratore, che li ha confermati"),
           "en": ("Allergens present", "Allergens declared by the restaurant, which confirmed them"),
           "es": ("Alérgenos presentes", "Alérgenos declarados por el restaurante, que los ha confirmado")}
VERIFICA = {"it": ("Da verificare", "Possibile presenza, non accertata", "non è una garanzia di assenza",
                   "possibile", "Frutta a guscio"),
            "en": ("To be checked", "Possible presence, not confirmed", "not a guarantee of absence",
                   "possible", "Tree nuts"),
            "es": ("Por verificar", "Posible presencia, no confirmada", "no es una garantía de ausencia",
                   "posible", "Frutos de cáscara")}


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_carta_legenda_allergeni_presenti_dichiarati_dal_ristoratore(menu, lingua):
    cli, crea, _ = menu
    mid, _v = crea(lingua)
    leg = _legenda(cli.get(f"/carta/{mid}?template=essenziale").get_data(as_text=True))
    etichetta, nota = LEGENDA[lingua]
    assert etichetta in leg and nota in leg


@pytest.mark.parametrize("template", ["essenziale", "osteria", "rivista", "griglia", "scena"])
@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_carta_da_verificare_graficamente_diversa_dalla_legenda(menu, template, lingua):
    cli, crea, _ = menu
    mid, _v = crea(lingua)
    html = cli.get(f"/carta/{mid}?template={template}").get_data(as_text=True)
    sez = _sezione_verifica(html)
    titolo, sotto, garanzia, poss, noci = VERIFICA[lingua]
    # non è un secondo «foot»: niente stessa classe, stesso filetto e stessi nomi in grassetto
    assert 'class="foot ' not in sez and 'class="foot"' not in sez
    assert "dashed" in sez and "font-style:italic" in sez
    assert "<b>" not in sez
    # titolo e sottotitolo espliciti, la spiegazione PRIMA dell'elenco dei piatti
    assert titolo in sez and sotto in sez
    assert sez.index(garanzia) < sez.index("Crêpe alla Nutella")
    assert f"{poss}: {noci}" in sez


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_carta_lingua_del_menu_niente_italiano_in_en_es(menu, lingua):
    cli, crea, _ = menu
    mid, _v = crea(lingua)
    sez = _sezione_verifica(cli.get(f"/carta/{mid}?template=essenziale").get_data(as_text=True))
    if lingua != "it":
        assert "Da verificare" not in sez and "Frutta a guscio" not in sez


def _pdf(monkeypatch, cli, mid):
    """PDF di riserva (reportlab): [(testo, nome del font)] di ogni paragrafo, + la risposta."""
    import reportlab.platypus as rp
    righe = []
    originale = rp.Paragraph

    class Registra(originale):
        def __init__(self, text, style=None, *a, **k):
            righe.append((str(text), getattr(style, "fontName", "")))
            super().__init__(text, style, *a, **k)

    monkeypatch.setattr(rp, "Paragraph", Registra)
    monkeypatch.delenv("PDFSHIFT_API_KEY", raising=False)
    r = cli.get(f"/v1/menu/{mid}/pdf?template=essenziale", headers=DISP_A)
    assert r.status_code == 200 and r.data[:4] == b"%PDF"
    return righe, r


PDF_TITOLI = {"it": ("ALLERGENI PRESENTI", "DA VERIFICARE"),
              "en": ("ALLERGENS PRESENT", "TO BE CHECKED"),
              "es": ("ALÉRGENOS PRESENTES", "POR VERIFICAR")}


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_pdf_riserva_presenti_e_da_verificare_distinti(menu, monkeypatch, lingua):
    cli, crea, _ = menu
    mid, _v = crea(lingua)
    righe, _r = _pdf(monkeypatch, cli, mid)
    testi = [t for t, _f in righe]
    t_pres, t_ver = PDF_TITOLI[lingua]
    assert t_pres in testi and t_ver in testi
    k = testi.index(t_ver)
    titolo, sotto, garanzia, poss, noci = VERIFICA[lingua]
    dopo = righe[k + 1:]
    assert sotto in dopo[0][0]
    # spiegazione prima dei piatti, piatti in corsivo e senza grassetto
    spieg = next(i for i, (t, _f) in enumerate(dopo) if garanzia in t)
    piatto = next(i for i, (t, _f) in enumerate(dopo) if "Semifreddo agli amaretti" in t)
    assert spieg < piatto
    t_p, f_p = dopo[piatto]
    assert f"{poss}: {noci}" in t_p and "<b>" not in t_p
    assert "Oblique" in f_p or "Italic" in f_p
    # la legenda dei presenti NON è in corsivo: i due elenchi non si confondono
    f_leg = next(f for t, f in righe[:k] if "<b>1</b>" in t)
    assert "Oblique" not in f_leg and "Italic" not in f_leg


SCHEDA_LAB = [("Allergeni presenti", "Allergens present", "Alérgenos presentes"),
              ("Da verificare", "To be checked", "Por verificar"),
              ("possibile presenza, non accertata", "possible presence, not confirmed",
               "posible presencia, no confirmada")]


@pytest.mark.parametrize("it,en,es", SCHEDA_LAB)
def test_scheda_ricetta_etichette_in_tre_lingue(it, en, es):
    js = (RADICE / "static" / "matter.js").read_text()
    i = js.index("async function _caricaAllergeniRicetta")
    corpo = js[i:js.index("\n}\n", i)]
    assert "_L({" in corpo
    for frase in (it, en, es):
        assert frase in corpo, frase


# ═════════ 1. motivi e avvertenze dei singoli ingredienti in it/en/es ═════════

def _tutti_i_motivi():
    out = []
    for voci in al._POSSIBILI.values():
        out += [m for _aid, m in voci]
    for _p, _t, voci in al._AMBIGUI:
        out += [m for _aid, m in voci]
    out += [al._MOTIVO_SCONOSCIUTO, al._MOTIVO_COMPOSTO, al._MOTIVO_SOLO_NOME]
    return sorted(set(out))


@pytest.mark.parametrize("lang", ["en", "es"])
def test_ogni_motivo_ha_la_traduzione(lang):
    mancanti = []
    for m in _tutti_i_motivi():
        t = al._traduci_motivo(m, lang)
        if not t or t == m or _ITALIANO.search(t):
            mancanti.append(m)
    assert mancanti == []


@pytest.mark.parametrize("lang,frase", [
    ("en", "apricot kernels"), ("es", "huesos de albaricoque"), ("it", "armelline")])
def test_analizza_motivi_nella_lingua(lang, frase):
    r = analizza_allergeni(["amaretti", "zorbaflex", "preparato per dolci"], lang=lang)
    motivo = next(p["motivo"] for p in r["possibili"] if p["id"] == 8)
    assert frase in motivo
    if lang != "it":
        for v in r["informazione_insufficiente"]:
            assert not _ITALIANO.search(v["motivo"]), v
        assert not _ITALIANO.search(r["warning"]), r["warning"]


def test_analizza_senza_lingua_resta_italiano():
    r = analizza_allergeni(["nutella"])
    assert all("varia secondo marca/ricetta" in p["motivo"] for p in r["possibili"])
    assert r["warning"].startswith("Possibile, da verificare")


@pytest.mark.parametrize("lang,inizio", [
    ("en", "Contains sulphites (allergen #12)"), ("es", "Contiene sulfitos (alérgeno #12)")])
def test_avvertenza_solfiti_nella_lingua(lang, inizio):
    assert analizza_allergeni(["prosecco"], lang=lang)["warning"].startswith(inizio)


@pytest.mark.parametrize("lang,possibile,insuff", [
    ("en", "Possible, to be checked", "Insufficient information"),
    ("es", "Posible, por verificar", "Información insuficiente")])
def test_deduci_motivi_warning_e_insufficienti_nella_lingua(client, lang, possibile, insuff):
    b = client.post("/v1/allergeni/deduci",
                    json={"ingredienti": ["nutella", "noccioline", "zorbaflex"], "lang": lang}).get_json()
    assert b["allergeni_possibili"]
    for p in b["allergeni_possibili"]:
        assert not _ITALIANO.search(p["motivo"]), p
    assert b["informazione_insufficiente"]
    for v in b["informazione_insufficiente"]:
        assert not _ITALIANO.search(v["motivo"]), v
    assert possibile in b["warning"] and insuff in b["warning"]


def test_ricetta_motivi_nella_lingua(client, monkeypatch):
    monkeypatch.setattr(db, "carica_grafo", lambda: _DBRicetta('["torrone", "zorbaflex"]'))
    b = client.get("/v1/ricetta/r1/allergeni?lang=es").get_json()
    assert b["allergeni_possibili"]
    for p in b["allergeni_possibili"]:
        assert "comprobar la etiqueta" in p["motivo"], p
    assert not _ITALIANO.search(b["warning"])


@pytest.mark.parametrize("lingua", ["en", "es"])
def test_menu_salva_motivi_e_warning_nella_lingua_del_menu(menu, lingua):
    _cli, crea, _ = menu
    _mid, voci = crea(lingua)
    crepe = voci[0]
    for p in crepe["allergeni_da_verificare"]:
        assert not _ITALIANO.search(p["motivo"]), p
    assert not _ITALIANO.search(crepe["allergeni_warning"])


# ═════════ 2. menu preesistenti: la limitazione va dichiarata ═════════

def _semina_menu_vecchio(fdb, mid="menu-vecchio0001", lingua="it"):
    # come lo salvava la versione precedente: nessun «allergeni_da_verificare», nessuna fonte
    fdb.ordine += 1
    fdb.righe[mid] = {"id": mid, "titolo": "Vecchio", "locale": "", "lingua": lingua,
                      "voci": [{"nome": "Crêpe alla Nutella", "allergeni": [1, 3, 7],
                                "allergeni_nomi": ["Glutine", "Uova", "Latte"]}],
                      "note": None, "tipo_menu": "food", "filosofia": "",
                      "tema_grafico": "essenziale", "proprietario": "d:" + DISP_A["X-Device-Id"],
                      "_ord": fdb.ordine}
    return mid


AVVISO = {"it": "creato prima", "en": "created before", "es": "se creó antes"}


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_get_menu_preesistente_ha_avviso(menu, lingua):
    cli, crea, fdb = menu
    mid = _semina_menu_vecchio(fdb, lingua=lingua)
    b = cli.get(f"/v1/menu/{mid}", headers=DISP_A).get_json()
    assert AVVISO[lingua] in (b.get("avviso_allergeni") or "")
    nuovo, _v = crea(lingua)
    assert not cli.get(f"/v1/menu/{nuovo}", headers=DISP_A).get_json().get("avviso_allergeni")


def test_crea_segna_la_fonte_degli_allergeni(menu):
    _cli, crea, _ = menu
    _mid, voci = crea("it", VOCI + [VOCE_MANUALE])
    assert [v["allergeni_fonte"] for v in voci] == ["dedotti", "dedotti", "dedotti", "ristoratore"]


@pytest.mark.parametrize("pdfshift", [True, False])
def test_pdf_menu_preesistente_avvisa_il_ristoratore(menu, monkeypatch, pdfshift):
    cli, crea, fdb = menu
    if not pdfshift:
        monkeypatch.delenv("PDFSHIFT_API_KEY", raising=False)
    vecchio = _semina_menu_vecchio(fdb)
    r = cli.get(f"/v1/menu/{vecchio}/pdf?template=essenziale", headers=DISP_A)
    assert r.status_code == 200
    assert r.headers.get("X-Matter-Avviso-Allergeni") == "menu-preesistente"
    # solo voci analizzate sugli ingredienti: nessun avviso (con «Spaghetti alle vongole», dedotta
    # dal nome, il valore è «informazioni-insufficienti»: test_allergeni_resa_dedotte_dal_nome)
    nuovo, _v = crea("it", VOCI[:2])
    r2 = cli.get(f"/v1/menu/{nuovo}/pdf?template=essenziale", headers=DISP_A)
    assert "X-Matter-Avviso-Allergeni" not in r2.headers
    nuovo2, _v2 = crea()
    r3 = cli.get(f"/v1/menu/{nuovo2}/pdf?template=essenziale", headers=DISP_A)
    assert r3.headers.get("X-Matter-Avviso-Allergeni") != "menu-preesistente"


@pytest.mark.parametrize("file,funzione", [("static/matter.js", "async function _scaricaPdfMenu"),
                                           ("templates/chat-nuovo.html", "function _generaCartaDaMenu")])
def test_frontend_mostra_avviso_menu_preesistente_al_download(file, funzione):
    src = (RADICE / file).read_text()
    i = src.index(funzione)
    corpo = src[i:src.index("\n  }\n", i) if file.endswith(".html") else src.index("\n}\n", i)]
    assert "X-Matter-Avviso-Allergeni" in corpo
    for frase in ("creato prima", "created before", "se creó antes"):
        assert frase in corpo, frase


# ═════════ 3. allergeni inseriti a mano: la sezione non è una verifica completa ═════════

MANUALI = {"it": ("non è una verifica completa del piatto", "dichiarati dal ristoratore",
                  "inseriti a mano"),
           "en": ("not a complete check of the dish", "declared by the restaurant", "entered by hand"),
           "es": ("no es una verificación completa del plato", "los declara el restaurante",
                  "introducidos a mano")}


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_carta_sezione_non_e_verifica_completa_con_manuali(menu, lingua):
    cli, crea, _ = menu
    mid, _v = crea(lingua, VOCI + [VOCE_MANUALE])
    sez = _sezione_verifica(cli.get(f"/carta/{mid}?template=essenziale").get_data(as_text=True))
    completa, dichiarati, a_mano = MANUALI[lingua]
    assert completa in sez and dichiarati in sez and a_mano in sez
    assert "Torta della casa" not in sez          # il piatto manuale non viene «verificato»


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_carta_sezione_non_e_verifica_completa_anche_senza_manuali(menu, lingua):
    cli, crea, _ = menu
    mid, _v = crea(lingua)
    sez = _sezione_verifica(cli.get(f"/carta/{mid}?template=essenziale").get_data(as_text=True))
    completa, dichiarati, a_mano = MANUALI[lingua]
    assert completa in sez and dichiarati in sez
    assert a_mano not in sez                      # la frase sui manuali solo se ci sono


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_pdf_sezione_non_e_verifica_completa_con_manuali(menu, monkeypatch, lingua):
    cli, crea, _ = menu
    mid, _v = crea(lingua, VOCI + [VOCE_MANUALE])
    righe, _r = _pdf(monkeypatch, cli, mid)
    testi = [t for t, _f in righe]
    k = testi.index(PDF_TITOLI[lingua][1])
    sez = " ".join(testi[k:])
    for frase in MANUALI[lingua]:
        assert frase in sez, frase
