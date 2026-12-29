"""Resa su carta e PDF delle voci «dedotte dal nome» e «non analizzate» (revisore 19/12 notte).

«Non voglio che il backend sappia distinguere una deduzione dal nome mentre il cliente vede una
lista presentata come se fosse completa. La resa deve essere esplicita:
- accanto alla voce: «Allergeni dedotti dal nome»;
- nell'avviso generale: spiegare che questa deduzione può essere incompleta e che per una
  valutazione più attendibile servono gli ingredienti effettivi.
Per le voci non analizzate, mantenere «Allergeni non analizzati». Non usare «potrebbero non
essere aggiornate»: non è un problema di aggiornamento temporale, ma di informazioni insufficienti.»

La frase di #797 («potrebbero non essere aggiornate») resta SOLO per i menu davvero preesistenti
(voci salvate prima del 19/12: né fonte né stato). Header X-Matter-Avviso-Allergeni:
«menu-preesistente» oppure «informazioni-insufficienti».

Nessun DB vero, nessuna rete, nessuna AI.
"""
import pytest

import routes.menu_builder as mb
from test_allergeni_revisione_terzo_giro import _pdf, _semina_menu_vecchio, menu  # noqa: F401
from test_g1_menu_proprietario import DISP_A
from conferma_carta_aiuto import conferma_tutte

TEMPLATE = ["essenziale", "osteria", "rivista", "griglia", "scena"]
LINGUE = ["it", "en", "es"]
HEADER = "X-Matter-Avviso-Allergeni"

DEDOTTA = {"nome": "Pizza margherita", "prezzo": "7"}            # solo nome, deducibile
NON_ANALIZZATA = {"nome": "Insalata della casa", "prezzo": "8"}  # solo nome, non deducibile
ANALIZZATA = {"nome": "Crema", "prezzo": "5", "ingredienti": ["latte", "uova"]}

SEGNO_DEDOTTA = {"it": "(allergeni dedotti dal nome)", "en": "(allergens inferred from the name)",
                 "es": "(alérgenos deducidos del nombre)"}
SEGNO_NON_ANALIZZATA = {"it": "(allergeni non analizzati)", "en": "(allergens not analysed)",
                        "es": "(alérgenos no analizados)"}
# avviso generale: deduzione dal nome (incompleta, servono gli ingredienti effettivi)
FRASE_DEDOTTE = {
    "it": "Per i piatti segnati «allergeni dedotti dal nome» gli allergeni sono ricavati solo dal "
          "nome del piatto: questa deduzione può essere incompleta. Per una valutazione più "
          "attendibile servono gli ingredienti effettivi.",
    "en": "For dishes marked «allergens inferred from the name», the allergens are inferred only "
          "from the name of the dish: this inference may be incomplete. A more reliable "
          "assessment requires the actual ingredients.",
    "es": "Para los platos marcados «alérgenos deducidos del nombre», los alérgenos se deducen "
          "solo del nombre del plato: esta deducción puede ser incompleta. Para una valoración "
          "más fiable hacen falta los ingredientes efectivos.",
}
# avviso generale: informazioni insufficienti (non è un problema di aggiornamento)
FRASE_INSUFFICIENTI = {
    "it": "Per i piatti segnati «allergeni non analizzati» le informazioni disponibili non bastano "
          "per indicare gli allergeni.",
    "en": "For dishes marked «allergens not analysed», the available information is not enough "
          "to identify the allergens.",
    "es": "Para los platos marcados «alérgenos no analizados», la información disponible no basta "
          "para indicar los alérgenos.",
}
CHIUSURA = {"it": "Per informazioni complete, chiedi al personale prima di ordinare.",
            "en": "For complete information, ask the staff before ordering.",
            "es": "Para información completa, pregunta al personal antes de pedir."}
# frase approvata in #797: solo per i menu davvero preesistenti
NON_AGGIORNATE = {"it": "potrebbero non essere aggiornate", "en": "may not be up to date",
                  "es": "podría no estar actualizada"}
AVVISO_797 = {
    "it": "Le informazioni sugli allergeni di questa carta potrebbero non essere aggiornate. "
          "Per informazioni complete, chiedi al personale prima di ordinare.",
    "en": "The allergen information on this menu may not be up to date. "
          "For complete information, ask the staff before ordering.",
    "es": "La información sobre alérgenos de esta carta podría no estar actualizada. "
          "Para información completa, pregunta al personal antes de pedir.",
}


def _crea(cli, fdb, voci, lingua):
    r = cli.post("/v1/menu/crea", json={"titolo": "Carta", "voci": [dict(v) for v in voci],
                                        "lingua": lingua}, headers=DISP_A)
    assert r.status_code == 200, r.get_json()
    # PR onesta-utente: qui si prova la resa di una carta CONFERMATA dal ristoratore
    conferma_tutte(cli, r.get_json()["id"], DISP_A)
    return r.get_json()["id"]


def _confermata(v):
    """Voce seminata nel db con la conferma del ristoratore (PR onesta-utente)."""
    v["allergeni_conferma"] = {"da": "d:" + DISP_A["X-Device-Id"], "il": "2026-12-27T10:00:00+00:00",
                               "firma": mb._firma_allergeni(v)}
    return v


def _carta(cli, mid, template="essenziale"):
    r = cli.get(f"/carta/{mid}?template={template}")
    assert r.status_code == 200
    return r.get_data(as_text=True), r


def _avviso(html):
    """Testo del riquadro in alto (uno solo) e la sua posizione."""
    assert html.count('class="avviso-allergeni"') == 1
    i = html.index('class="avviso-allergeni"')
    return html[html.index(">", i) + 1:html.index("</div>", i)], i


# ═════════ carta web (lo stesso HTML va a PDFShift): 5 template × 3 lingue ═════════

@pytest.mark.parametrize("template", TEMPLATE)
@pytest.mark.parametrize("lingua", LINGUE)
def test_carta_voce_dedotta_dal_nome_segnata_e_spiegata(menu, template, lingua):
    cli, _c, fdb = menu
    mid = _crea(cli, fdb, [DEDOTTA, ANALIZZATA], lingua)
    html, r = _carta(cli, mid, template)
    # segno accanto alla voce, una sola volta, dopo i numeri degli allergeni
    assert html.count('class="dedotta-dal-nome"') == 1
    j = html.index('class="dedotta-dal-nome"')
    assert html.rindex("Pizza margherita", 0, j) > html.rindex("<body", 0, j)
    assert '<sup class="al">1,7</sup>' in html[j - 200:j]
    assert SEGNO_DEDOTTA[lingua] in html[j:j + 400]
    assert html.count(SEGNO_DEDOTTA[lingua]) == 1
    assert 'class="non-analizzata"' not in html
    # avviso in alto, prima dei piatti: deduzione incompleta + ingredienti effettivi
    testo, i = _avviso(html)
    assert i < html.index("Pizza margherita", i)
    assert testo == f"{FRASE_DEDOTTE[lingua]} {CHIUSURA[lingua]}"
    assert NON_AGGIORNATE[lingua] not in html
    assert r.headers.get(HEADER) == "informazioni-insufficienti"


@pytest.mark.parametrize("template", TEMPLATE)
@pytest.mark.parametrize("lingua", LINGUE)
def test_carta_voce_non_analizzata_informazioni_insufficienti(menu, template, lingua):
    cli, _c, fdb = menu
    mid = _crea(cli, fdb, [NON_ANALIZZATA, ANALIZZATA], lingua)
    html, r = _carta(cli, mid, template)
    assert html.count('class="non-analizzata"') == 1
    j = html.index('class="non-analizzata"')
    assert SEGNO_NON_ANALIZZATA[lingua] in html[j:j + 400]
    assert 'class="dedotta-dal-nome"' not in html
    testo, _i = _avviso(html)
    assert testo == f"{FRASE_INSUFFICIENTI[lingua]} {CHIUSURA[lingua]}"
    # non è un problema di aggiornamento temporale
    assert NON_AGGIORNATE[lingua] not in html
    assert r.headers.get(HEADER) == "informazioni-insufficienti"


@pytest.mark.parametrize("lingua", LINGUE)
def test_carta_menu_preesistente_tiene_la_frase_di_797(menu, lingua):
    cli, _c, fdb = menu
    mid = _semina_menu_vecchio(fdb, lingua=lingua)
    html, r = _carta(cli, mid)
    testo, _i = _avviso(html)
    assert testo.startswith(AVVISO_797[lingua])
    assert FRASE_INSUFFICIENTI[lingua] not in html and FRASE_DEDOTTE[lingua] not in html
    assert html.count(SEGNO_NON_ANALIZZATA[lingua]) == 1
    assert r.headers.get(HEADER) == "menu-preesistente"


@pytest.mark.parametrize("template", TEMPLATE)
@pytest.mark.parametrize("lingua", LINGUE)
def test_carta_menu_misto_frasi_pertinenti_senza_duplicati(menu, template, lingua):
    cli, _c, fdb = menu
    mid = _crea(cli, fdb, [NON_ANALIZZATA, DEDOTTA, ANALIZZATA], lingua)
    html, r = _carta(cli, mid, template)
    assert html.count('class="non-analizzata"') == 1
    assert html.count('class="dedotta-dal-nome"') == 1
    testo, _i = _avviso(html)
    assert testo == f"{FRASE_INSUFFICIENTI[lingua]} {FRASE_DEDOTTE[lingua]} {CHIUSURA[lingua]}"
    assert testo.count(CHIUSURA[lingua]) == 1
    assert NON_AGGIORNATE[lingua] not in html
    assert r.headers.get(HEADER) == "informazioni-insufficienti"


@pytest.mark.parametrize("lingua", LINGUE)
def test_carta_menu_preesistente_con_voce_dedotta(menu, lingua):
    """Caso misto: voce di prima del 19/12 + voce dedotta dal nome. Frase di #797 (con la sua
    chiusura) + frase sulla deduzione, la chiusura non si ripete."""
    cli, _c, fdb = menu
    mid = _semina_menu_vecchio(fdb, lingua=lingua)
    fdb.righe[mid]["voci"].append(_confermata({"nome": "Pizza margherita", "allergeni": [1, 7],
                                               "allergeni_fonte": "dedotti",
                                               "allergeni_stato": "dedotta_dal_nome"}))
    html, r = _carta(cli, mid)
    testo, _i = _avviso(html)
    assert testo.startswith(AVVISO_797[lingua])
    assert testo.endswith(FRASE_DEDOTTE[lingua])
    assert testo.count(CHIUSURA[lingua]) == 1
    assert FRASE_INSUFFICIENTI[lingua] not in testo
    assert html.count('class="dedotta-dal-nome"') == 1
    assert html.count('class="non-analizzata"') == 1
    assert r.headers.get(HEADER) == "menu-preesistente"


def test_carta_menu_tutto_analizzato_nessun_avviso(menu):
    cli, _c, fdb = menu
    mid = _crea(cli, fdb, [ANALIZZATA], "it")
    html, r = _carta(cli, mid)
    assert 'class="avviso-allergeni"' not in html
    assert 'class="dedotta-dal-nome"' not in html and 'class="non-analizzata"' not in html
    assert HEADER not in r.headers


def test_pdfshift_riceve_segno_e_avviso_e_header(menu, monkeypatch):
    cli, _c, fdb = menu
    mid = _crea(cli, fdb, [NON_ANALIZZATA, DEDOTTA], "es")
    inviato = {}

    def finto(source, timeout=35):
        inviato["html"] = source
        return b"%PDF-finto"
    monkeypatch.setattr(mb, "_pdf_via_pdfshift", finto)
    r = cli.get(f"/v1/menu/{mid}/pdf?template=rivista", headers=DISP_A)
    assert r.status_code == 200
    assert SEGNO_DEDOTTA["es"] in inviato["html"] and FRASE_DEDOTTE["es"] in inviato["html"]
    assert FRASE_INSUFFICIENTI["es"] in inviato["html"]
    assert r.headers.get(HEADER) == "informazioni-insufficienti"


# ═════════ PDF di riserva (reportlab): 3 lingue ═════════

def _testi_pdf(monkeypatch, cli, mid):
    righe, r = _pdf(monkeypatch, cli, mid)
    return [t for t, _f in righe], r


def _avviso_pdf(testi, lingua):
    """L'unico paragrafo d'avviso in alto (contiene la chiusura «chiedi al personale»)."""
    avvisi = [t for t in testi if CHIUSURA[lingua] in t]
    assert len(avvisi) == 1
    return avvisi[0]


@pytest.mark.parametrize("lingua", LINGUE)
def test_pdf_riserva_voce_dedotta_dal_nome(menu, monkeypatch, lingua):
    cli, _c, fdb = menu
    mid = _crea(cli, fdb, [DEDOTTA, ANALIZZATA], lingua)
    testi, r = _testi_pdf(monkeypatch, cli, mid)
    segnate = [t for t in testi if SEGNO_DEDOTTA[lingua] in t]
    assert len(segnate) == 1 and segnate[0].startswith("Pizza margherita")
    avviso = _avviso_pdf(testi, lingua)
    assert avviso == f"{FRASE_DEDOTTE[lingua]} {CHIUSURA[lingua]}"
    assert testi.index(avviso) < testi.index(segnate[0])
    assert not any(NON_AGGIORNATE[lingua] in t for t in testi)
    assert r.headers.get(HEADER) == "informazioni-insufficienti"


@pytest.mark.parametrize("lingua", LINGUE)
def test_pdf_riserva_voce_non_analizzata(menu, monkeypatch, lingua):
    cli, _c, fdb = menu
    mid = _crea(cli, fdb, [NON_ANALIZZATA, ANALIZZATA], lingua)
    testi, r = _testi_pdf(monkeypatch, cli, mid)
    segnate = [t for t in testi if SEGNO_NON_ANALIZZATA[lingua] in t]
    assert len(segnate) == 1 and segnate[0].startswith("Insalata della casa")
    assert _avviso_pdf(testi, lingua) == f"{FRASE_INSUFFICIENTI[lingua]} {CHIUSURA[lingua]}"
    assert not any(NON_AGGIORNATE[lingua] in t for t in testi)
    assert r.headers.get(HEADER) == "informazioni-insufficienti"


@pytest.mark.parametrize("lingua", LINGUE)
def test_pdf_riserva_menu_preesistente(menu, monkeypatch, lingua):
    cli, _c, fdb = menu
    mid = _semina_menu_vecchio(fdb, lingua=lingua)
    testi, r = _testi_pdf(monkeypatch, cli, mid)
    avviso = _avviso_pdf(testi, lingua)
    assert avviso.startswith(AVVISO_797[lingua])
    assert FRASE_INSUFFICIENTI[lingua] not in avviso and FRASE_DEDOTTE[lingua] not in avviso
    assert r.headers.get(HEADER) == "menu-preesistente"


@pytest.mark.parametrize("lingua", LINGUE)
def test_pdf_riserva_menu_misto(menu, monkeypatch, lingua):
    cli, _c, fdb = menu
    mid = _crea(cli, fdb, [NON_ANALIZZATA, DEDOTTA, ANALIZZATA], lingua)
    testi, r = _testi_pdf(monkeypatch, cli, mid)
    assert len([t for t in testi if SEGNO_DEDOTTA[lingua] in t]) == 1
    assert len([t for t in testi if SEGNO_NON_ANALIZZATA[lingua] in t]) == 1
    assert _avviso_pdf(testi, lingua) == (f"{FRASE_INSUFFICIENTI[lingua]} {FRASE_DEDOTTE[lingua]} "
                                          f"{CHIUSURA[lingua]}")
    assert not any(NON_AGGIORNATE[lingua] in t for t in testi)
    assert r.headers.get(HEADER) == "informazioni-insufficienti"


@pytest.mark.parametrize("lingua", LINGUE)
def test_pdf_riserva_menu_preesistente_con_voce_dedotta(menu, monkeypatch, lingua):
    cli, _c, fdb = menu
    mid = _semina_menu_vecchio(fdb, lingua=lingua)
    fdb.righe[mid]["voci"].append(_confermata({"nome": "Pizza margherita", "allergeni": [1, 7],
                                               "allergeni_fonte": "dedotti",
                                               "allergeni_stato": "dedotta_dal_nome"}))
    testi, r = _testi_pdf(monkeypatch, cli, mid)
    avviso = _avviso_pdf(testi, lingua)
    assert avviso.startswith(AVVISO_797[lingua]) and avviso.endswith(FRASE_DEDOTTE[lingua])
    assert len([t for t in testi if SEGNO_DEDOTTA[lingua] in t]) == 1
    assert r.headers.get(HEADER) == "menu-preesistente"
