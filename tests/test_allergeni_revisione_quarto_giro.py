"""Allergeni — correzioni del revisore 19/12, quarto giro (PR #797), prima del merge.

1. Menu preesistenti: un avviso anche sulla CARTA PUBBLICA (non solo al ristoratore). Il
   cliente può consultare una carta che non ha mai ricevuto la nuova analisi. Frase breve,
   visibile, non allarmistica, in it/en/es secondo la lingua del menu; vale per la carta web
   (lo stesso HTML va a PDFShift) e per il PDF di riserva.
2. Le voci salvate con /salva e non ricalcolate devono essere RICONOSCIBILI come contenuti non
   analizzati (non solo trattate internamente come preesistenti): segno visibile sulla voce,
   in carta e PDF, e messaggio al ristoratore dove salva.
3. «Chiedere al personale» non deve essere l'unica informazione: legenda dei presenti e
   distinzione certi/possibili restano.
4. Motivi nella lingua di creazione: oggi non compaiono in nessuna resa (carta, PDF). Test di
   guardia: se un giorno comparissero, questo test lo segnala.

Nessun DB vero, nessuna rete, nessuna AI.
"""
import pathlib

import pytest

import routes.menu_builder as mb
from test_allergeni_revisione_terzo_giro import (VOCI, _pdf, _semina_menu_vecchio,  # noqa: F401
                                                 menu)
from test_g1_menu_proprietario import DISP_A

RADICE = pathlib.Path(__file__).resolve().parent.parent
TEMPLATE = ["essenziale", "osteria", "rivista", "griglia", "scena"]

AVVISO_CARTA = {
    "it": "Le informazioni sugli allergeni di questa carta potrebbero non essere aggiornate. "
          "Per informazioni complete, chiedi al personale prima di ordinare.",
    "en": "The allergen information on this menu may not be up to date. "
          "For complete information, ask the staff before ordering.",
    "es": "La información sobre alérgenos de esta carta podría no estar actualizada. "
          "Para información completa, pregunta al personal antes de pedir.",
}
NON_ANALIZZATI = {"it": "allergeni non analizzati", "en": "allergens not analysed",
                  "es": "alérgenos no analizados"}
PRESENTI = {"it": "Allergeni presenti", "en": "Allergens present", "es": "Alérgenos presentes"}
VOCE_NUOVA = {"nome": "Tiramisù della nonna", "prezzo": "6",
              "ingredienti": ["mascarpone", "uova", "savoiardi", "caffè"]}


def _carta(cli, mid, template="essenziale"):
    return cli.get(f"/carta/{mid}?template={template}").get_data(as_text=True)


def _salva(cli, mid, voci, **extra):
    r = cli.post(f"/v1/menu/{mid}/salva", json={"voci": voci, **extra}, headers=DISP_A)
    assert r.status_code == 200, r.get_json()
    return r.get_json()


def _menu_con_voce_salvata(cli, crea, lingua):
    """Menu creato con /crea (voci analizzate) + una voce aggiunta dopo SENZA analisi, come la
    scriveva /salva prima del ricalcolo lato server (PR salva-ricalcola-allergeni): oggi /salva
    analizza, quindi la voce si mette direttamente nel db finto."""
    mid, voci = crea(lingua)
    voci.append(dict(VOCE_NUOVA))
    return mid


# ═════════ 1. avviso sulla carta pubblica dei menu preesistenti ═════════

@pytest.mark.parametrize("template", TEMPLATE)
@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_carta_menu_preesistente_avvisa_il_cliente_prima_dei_piatti(menu, template, lingua):
    cli, _crea, fdb = menu
    vecchio = _semina_menu_vecchio(fdb, lingua=lingua)
    html = _carta(cli, vecchio, template)
    assert AVVISO_CARTA[lingua] in html
    # visibile: in alto, prima del primo piatto (non nascosto in fondo alla legenda)
    assert html.index(AVVISO_CARTA[lingua]) < html.index("Crêpe alla Nutella")
    # non allarmistico: una nota (role="note"), niente maiuscolo urlato
    i = html.index('class="avviso-allergeni"')
    blocco = html[i:html.index("</div>", i)]
    assert 'role="note"' in blocco and "uppercase" not in blocco
    # le altre due lingue non compaiono
    for altra, frase in AVVISO_CARTA.items():
        if altra != lingua:
            assert frase not in html


@pytest.mark.parametrize("template", TEMPLATE)
def test_carta_menu_nuovo_senza_avviso(menu, template):
    cli, crea, _ = menu
    # «Spaghetti alle vongole» (solo nome) è «dedotta dal nome» e dal 19/12 notte ha il suo
    # avviso (test_allergeni_resa_dedotte_dal_nome): qui solo voci analizzate sugli ingredienti
    mid, _v = crea("it", VOCI[:2])
    html = _carta(cli, mid, template)
    assert 'class="avviso-allergeni"' not in html
    assert AVVISO_CARTA["it"] not in html
    # menu nuovo con una voce dedotta dal nome: mai la frase dei menu preesistenti
    mid2, _v2 = crea("it")
    assert AVVISO_CARTA["it"] not in _carta(cli, mid2, template)


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_carta_preesistente_chiedere_al_personale_non_e_l_unica_informazione(menu, lingua):
    cli, _crea, fdb = menu
    vecchio = _semina_menu_vecchio(fdb, lingua=lingua)
    html = _carta(cli, vecchio)
    assert AVVISO_CARTA[lingua] in html
    # PR onesta-utente (cambia rispetto al quarto giro): i numeri di un menu di prima del 19/12
    # vengono da un'analisi vecchia mai confermata dal ristoratore, quindi non escono più come
    # «Allergeni presenti». Il cliente non resta senza informazione: avviso in alto + segno
    # «allergeni non analizzati» accanto al piatto, con l'invito a chiedere al personale.
    assert PRESENTI[lingua] not in html and '<sup class="al">' not in html
    assert html.count('class="non-analizzata"') == 1


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_carta_salvata_con_salva_avvisa_e_tiene_da_verificare(menu, lingua):
    cli, crea, _ = menu
    mid = _menu_con_voce_salvata(cli, crea, lingua)
    html = _carta(cli, mid)
    assert AVVISO_CARTA[lingua] in html
    # la distinzione certi/possibili delle voci analizzate resta
    assert 'class="foot-verifica"' in html and PRESENTI[lingua] in html


def test_pdfshift_riceve_la_carta_con_avviso(menu, monkeypatch):
    cli, _crea, fdb = menu
    vecchio = _semina_menu_vecchio(fdb, lingua="en")
    inviato = {}

    def finto(source, timeout=35):
        inviato["html"] = source
        return b"%PDF-finto"
    monkeypatch.setattr(mb, "_pdf_via_pdfshift", finto)
    r = cli.get(f"/v1/menu/{vecchio}/pdf?template=osteria", headers=DISP_A)
    assert r.status_code == 200
    assert AVVISO_CARTA["en"] in inviato["html"]
    assert NON_ANALIZZATI["en"] in inviato["html"]


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_pdf_riserva_menu_preesistente_avvisa_il_cliente(menu, monkeypatch, lingua):
    cli, _crea, fdb = menu
    vecchio = _semina_menu_vecchio(fdb, lingua=lingua)
    righe, _r = _pdf(monkeypatch, cli, vecchio)
    testi = [t for t, _f in righe]
    k = next(i for i, t in enumerate(testi) if AVVISO_CARTA[lingua] in t)
    piatto = next(i for i, t in enumerate(testi) if "Crêpe alla Nutella" in t)
    assert k < piatto                                  # in alto, prima dei piatti


def test_pdf_riserva_menu_nuovo_senza_avviso(menu, monkeypatch):
    cli, crea, _ = menu
    mid, _v = crea("it")
    righe, _r = _pdf(monkeypatch, cli, mid)
    testi = " ".join(t for t, _f in righe)
    assert AVVISO_CARTA["it"] not in testi
    assert NON_ANALIZZATI["it"] not in testi


# ═════════ 2. voci salvate con /salva: riconoscibili come non analizzate ═════════

@pytest.mark.parametrize("template", TEMPLATE)
@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_carta_voce_salvata_con_salva_segnata_non_analizzata(menu, template, lingua):
    cli, crea, _ = menu
    mid = _menu_con_voce_salvata(cli, crea, lingua)
    html = _carta(cli, mid, template)
    # una sola voce non analizzata -> un solo segno, accanto a quella voce
    assert html.count('class="non-analizzata"') == 1
    j = html.index('class="non-analizzata"')
    assert html.rindex("Tiramisù della nonna", 0, j) > html.rindex("Spaghetti alle vongole", 0, j)
    assert NON_ANALIZZATI[lingua] in html[j:j + 400]
    # spiegato in chiaro nell'avviso in alto
    assert f"«{NON_ANALIZZATI[lingua]}»" in html


def test_carta_menu_nuovo_nessuna_voce_segnata(menu):
    cli, crea, _ = menu
    mid, _v = crea("it")
    assert 'class="non-analizzata"' not in _carta(cli, mid)


def test_carta_salva_dal_builder_nessuna_voce_segnata(menu):
    """Il builder a form (static/menu-nuovo.js) risalva le voci SENZA i campi allergeni. Prima
    del ricalcolo lato server nessuna voce restava analizzata (tutte segnate); ora /salva
    ricalcola e la carta non segna nessuna voce (PR salva-ricalcola-allergeni)."""
    cli, crea, _ = menu
    mid, _v = crea("it")
    _salva(cli, mid, [{"nome": v["nome"], "prezzo": v.get("prezzo", ""),
                       **({"ingredienti": v["ingredienti"]} if v.get("ingredienti") else {})}
                      for v in VOCI])
    assert _carta(cli, mid).count('class="non-analizzata"') == 0


def test_carta_voce_manuale_non_segnata_come_salvata(menu):
    """Gli allergeni inseriti a mano a /crea hanno già la loro frase («inseriti a mano»): non
    ricevono il segno delle voci salvate senza analisi."""
    cli, crea, _ = menu
    manuale = {"nome": "Torta della casa", "prezzo": "5", "allergeni": [1, 3]}
    mid, _v = crea("it", VOCI + [manuale])
    assert 'class="non-analizzata"' not in _carta(cli, mid)


@pytest.mark.parametrize("lingua", ["it", "en", "es"])
def test_pdf_riserva_voce_salvata_segnata_non_analizzata(menu, monkeypatch, lingua):
    cli, crea, _ = menu
    mid = _menu_con_voce_salvata(cli, crea, lingua)
    righe, _r = _pdf(monkeypatch, cli, mid)
    testi = [t for t, _f in righe]
    segnate = [t for t in testi if NON_ANALIZZATI[lingua] in t and "«" not in t]
    assert len(segnate) == 1 and "Tiramisù della nonna" in segnate[0]
    assert any(AVVISO_CARTA[lingua] in t for t in testi)


@pytest.mark.parametrize("lingua,frase", [("it", "non sono state analizzate"),
                                          ("en", "have not been analysed"),
                                          ("es", "no se han analizado")])
def test_salva_e_get_dicono_al_ristoratore_quali_voci_non_sono_analizzate(menu, lingua, frase,
                                                                         monkeypatch):
    cli, crea, _ = menu
    mid, voci = crea(lingua)
    # oggi /salva analizza: una voce resta «non analizzata» solo se l'analisi fallisce
    import routes.allergeni as al
    vera = al.analizza_allergeni

    def rotta_per_il_tiramisu(ingr, nome_piatto="", lang="it"):
        if nome_piatto == "Tiramisù della nonna":
            raise RuntimeError("analisi rotta")
        return vera(ingr, nome_piatto=nome_piatto, lang=lang)
    monkeypatch.setattr(al, "analizza_allergeni", rotta_per_il_tiramisu)
    b = _salva(cli, mid, list(voci) + [dict(VOCE_NUOVA)])
    assert b["voci_non_analizzate"] == ["Tiramisù della nonna"]
    assert frase in b["avviso_voci_non_analizzate"]
    g = cli.get(f"/v1/menu/{mid}", headers=DISP_A).get_json()
    assert g["voci_non_analizzate"] == ["Tiramisù della nonna"]
    assert frase in g["avviso_voci_non_analizzate"]


def test_salva_tutte_analizzate_nessun_avviso(menu):
    cli, crea, _ = menu
    mid, voci = crea("it")
    b = _salva(cli, mid, list(voci))          # stesse voci restituite intere: restano analizzate
    assert b.get("voci_non_analizzate") == []
    assert "avviso_voci_non_analizzate" not in b


def test_builder_mostra_le_voci_non_analizzate_dopo_il_salvataggio():
    js = (RADICE / "static" / "menu-nuovo.js").read_text()
    i = js.index("function salvaMenu()")
    corpo = js[i:js.index("\n  }\n", i)]
    assert "voci_non_analizzate" in corpo
    for frase in ("non analizzat", "not analysed", "no analizad"):
        assert frase in corpo, frase


# ═════════ 4. motivi nella lingua di creazione: non compaiono in nessuna resa (guardia) ═════════

def test_motivi_salvati_non_compaiono_su_carta_e_pdf(menu, monkeypatch):
    cli, crea, fdb = menu
    mid, voci = crea("it")
    motivi = [p["motivo"] for v in voci for p in v.get("allergeni_da_verificare", [])]
    assert motivi
    _salva(cli, mid, list(voci), lingua="en")     # il menu ora si mostra in inglese
    html = _carta(cli, mid)
    righe, _r = _pdf(monkeypatch, cli, mid)
    pdf = " ".join(t for t, _f in righe)
    for m in motivi:
        assert m[:40] not in html and m[:40] not in pdf
