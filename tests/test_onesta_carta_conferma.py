"""PR onesta-utente, difetto 1 (audit FE-02 e FE-03, 27/12): la carta pubblica presentava gli
allergeni DEDOTTI dall'app come «informazione certa dichiarata dal ristoratore» e stampava i
bollini dieta in automatico, senza che il ristoratore avesse confermato nulla.

Regola nuova (ALL-1; D.Lgs 231/2017 art. 19: la responsabilità dell'informazione è dell'operatore):
- sulla carta pubblica (e sul PDF) allergeni e bollini compaiono come dichiarati SOLO dopo una
  conferma esplicita del ristoratore, piatto per piatto, salvata con chi e quando;
- senza conferma: «allergeni in verifica: chiedere al personale» (IT/EN/ES), nessun numero,
  nessuna legenda, nessun «Da verificare», NESSUN bollino dieta;
- la conferma vale per il piatto così com'è: se cambiano ingredienti o risultato dell'analisi
  decade da sola; quella mandata dal client si butta; una voce non analizzata non si conferma;
- fail-safe: conferma assente o illeggibile = nessuna dichiarazione.

Db finto in memoria (quello dei test G1), nessuna rete, nessuna AI."""
import json
from datetime import datetime

import pytest

import routes.menu_builder as mb
from conferma_carta_aiuto import mostrato as _mostrato
from test_g1_menu_proprietario import DEV_A, DISP_A, DISP_B, UTENTE_A, FakeDB, _crea_app

TEMPLATE = ["essenziale", "osteria", "rivista", "griglia", "scena"]
LINGUE = ["it", "en", "es"]

TIRAMISU = {"nome": "Tiramisù della casa", "prezzo": "6",
            "ingredienti": ["mascarpone", "uova", "savoiardi", "caffè"]}
CREPE = {"nome": "Crêpe alla Nutella", "prezzo": "6", "ingredienti": ["farina", "latte", "uova", "nutella"]}
PATATE = {"nome": "Patate al forno", "prezzo": "4", "ingredienti": ["patate", "olio", "rosmarino"]}
VUOTA = {"nome": "Piatto del giorno", "prezzo": "9"}          # nessun dato: non analizzata
VOCI = [TIRAMISU, CREPE, PATATE]

IN_VERIFICA = {"it": "allergeni in verifica: chiedere al personale",
               "en": "allergens being checked: ask the staff",
               "es": "alérgenos en verificación: preguntar al personal"}
AVVISO_IN_VERIFICA = {
    "it": "Per i piatti segnati «allergeni in verifica» il ristoratore non ha ancora confermato gli allergeni.",
    "en": "For dishes marked «allergens being checked», the restaurant has not confirmed the allergens yet.",
    "es": "Para los platos marcados «alérgenos en verificación», el restaurante todavía no ha confirmado "
          "los alérgenos.",
}
PRESENTI = {"it": "Allergeni presenti", "en": "Allergens present", "es": "Alérgenos presentes"}
DICHIARATI = {"it": "Allergeni dichiarati dal ristoratore, che li ha confermati piatto per piatto",
              "en": "Allergens declared by the restaurant, which confirmed them dish by dish",
              "es": "Alérgenos declarados por el restaurante, que los ha confirmado plato por plato"}
VECCHIA_FRASE = ("Informazione certa", "Certain information", "Información cierta")
# testi dei bollini (menu_grafica._diet_txt), in minuscolo come li stampa la carta
BOLLINI = ("vegano", "vegetariano", "senza glutine", "senza lattosio")


@pytest.fixture
def menu(monkeypatch):
    fdb = FakeDB()
    cli = _crea_app(monkeypatch, fdb)
    return cli, fdb


def _crea(cli, voci=VOCI, lingua="it", headers=DISP_A):
    r = cli.post("/v1/menu/crea", json={"titolo": "Carta", "lingua": lingua,
                                        "voci": [dict(v) for v in voci]}, headers=headers)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["id"], r.get_json()


def _carta(cli, mid, template="essenziale"):
    r = cli.get(f"/carta/{mid}?template={template}")
    assert r.status_code == 200
    return r.get_data(as_text=True)


def _stato(cli, mid, headers=DISP_A):
    r = cli.get(f"/v1/menu/{mid}", headers=headers)
    assert r.status_code == 200
    return r.get_json()["allergeni_voci"]


def _conferma(cli, mid, indice, headers=DISP_A, **extra):
    """Come il pulsante dell'editor: impronta e ciò che il pannello mostra (revisione #870, P1)."""
    st = _stato(cli, mid, headers)[indice]
    imp = extra.pop("impronta", None) or st["impronta"]
    extra.setdefault("mostrato", _mostrato(st))
    return cli.post(f"/v1/menu/{mid}/allergeni/conferma", headers=headers,
                    json={"indice": indice, "impronta": imp, **extra})


def _bollini(html):
    """Testo dei bollini dieta: le righe `diet`/`v-diet` dei template. Basta cercare le parole
    nella pagina: titoli, descrizioni e avvisi di questi test non le contengono."""
    basso = html.lower()
    return [b for b in BOLLINI if b in basso]


# ═════════ 1. senza conferma: nessuna dichiarazione al cliente ═════════

@pytest.mark.parametrize("template", TEMPLATE)
@pytest.mark.parametrize("lingua", LINGUE)
def test_carta_senza_conferma_niente_numeri_legenda_bollini(menu, template, lingua):
    cli, _fdb = menu
    mid, _b = _crea(cli, lingua=lingua)
    html = _carta(cli, mid, template)
    assert '<sup class="al">' not in html                 # nessun numero accanto ai piatti
    assert PRESENTI[lingua] not in html                    # nessuna legenda «presenti»
    assert 'class="foot-verifica"' not in html             # nessun «possibile» dedotto
    assert _bollini(html) == []                            # nessun bollino dieta
    assert not any(f in html for f in VECCHIA_FRASE)
    # ogni piatto ha il suo segno, nella lingua del menu
    assert html.count('class="in-verifica"') == 3
    assert html.count(IN_VERIFICA[lingua]) == 3
    for altra, frase in IN_VERIFICA.items():
        if altra != lingua:
            assert frase not in html
    # avviso in alto, prima del primo piatto
    assert AVVISO_IN_VERIFICA[lingua] in html
    assert html.index(AVVISO_IN_VERIFICA[lingua]) < html.index("Tiramisù della casa")


def test_render_anteprima_uguale_alla_carta(menu):
    """/v1/menu/<mid>/render (anteprima dell'editor) = /carta: il ristoratore vede ciò che vede il
    cliente."""
    cli, _fdb = menu
    mid, _b = _crea(cli)
    r = cli.get(f"/v1/menu/{mid}/render?template=essenziale")
    assert r.get_data(as_text=True) == _carta(cli, mid)


def test_editor_vede_allergeni_dedotti_certi_possibili_e_bollini(menu):
    cli, _fdb = menu
    mid, b = _crea(cli)
    for stato in (b["allergeni_voci"], _stato(cli, mid)):     # risposta di /crea e GET
        tir, crepe, patate = stato
        assert [a["nome"] for a in tir["certi"]] == ["Glutine", "Uova", "Latte"]
        assert {p["id"] for p in crepe["possibili"]} == {6, 8} and all(p["motivo"] for p in crepe["possibili"])
        assert patate["dieta"]["vegano"] is True and patate["certi"] == []
        assert all(v["confermabile"] and not v["confermata"] and v["confermata_il"] is None
                   for v in stato)
        assert all(v["impronta"].startswith("sha256:") for v in stato)


# ═════════ 2. la conferma: chi, quando, cosa ═════════

def test_conferma_salvata_con_chi_e_quando(menu):
    cli, fdb = menu
    mid, _b = _crea(cli)
    r = _conferma(cli, mid, 0)
    assert r.status_code == 200, r.get_json()
    c = fdb.righe[mid]["voci"][0]["allergeni_conferma"]
    # revisione interna #870 (P3): per l'anonimo solo l'impronta del dispositivo, mai il suo uuid
    assert c["da"] == mb._impronta_chi("d:" + DEV_A) and c["da"].startswith("d:sha256:")
    assert DEV_A not in json.dumps(fdb.righe[mid]["voci"])
    assert datetime.fromisoformat(c["il"]).utcoffset().total_seconds() == 0     # UTC
    assert c["firma"]["allergeni"] == [1, 3, 7] and c["firma"]["impronta"].startswith("sha256:")
    stato = r.get_json()["allergeni_voci"]
    assert stato[0]["confermata"] is True and stato[0]["confermata_il"] == c["il"]
    assert stato[1]["confermata"] is False and stato[2]["confermata"] is False


def test_conferma_con_account_registra_l_utente(menu):
    cli, fdb = menu
    mid, _b = _crea(cli, headers=UTENTE_A)
    assert _conferma(cli, mid, 0, headers=UTENTE_A).status_code == 200
    assert fdb.righe[mid]["voci"][0]["allergeni_conferma"]["da"] == "u:101"


@pytest.mark.parametrize("lingua", LINGUE)
def test_dopo_la_conferma_il_piatto_e_dichiarato_gli_altri_restano_in_verifica(menu, lingua):
    cli, _fdb = menu
    mid, _b = _crea(cli, lingua=lingua)
    assert _conferma(cli, mid, 1).status_code == 200            # solo la crêpe
    assert _conferma(cli, mid, 2).status_code == 200            # e le patate
    html = _carta(cli, mid)
    assert 'Crêpe alla Nutella<sup class="al">1,3,7</sup>' in html
    assert PRESENTI[lingua] in html and DICHIARATI[lingua] in html
    assert 'class="foot-verifica"' in html                      # possibili confermati: sezione a parte
    assert "vegano" in html.lower() or "vegan" in html.lower()  # bollino delle patate, confermato
    assert html.count('class="in-verifica"') == 1               # il tiramisù no
    assert '<sup class="al">1,3,7</sup>' in html and "Tiramisù della casa<sup" not in html


def test_ritiro_della_conferma(menu):
    cli, fdb = menu
    mid, _b = _crea(cli)
    _conferma(cli, mid, 0)
    r = _conferma(cli, mid, 0, conferma=False)
    assert r.status_code == 200
    assert "allergeni_conferma" not in fdb.righe[mid]["voci"][0]
    assert _carta(cli, mid).count('class="in-verifica"') == 3


# ═════════ 3. la conferma vale per il piatto così com'è ═════════

def test_salvare_lo_stesso_piatto_conserva_la_conferma(menu):
    cli, fdb = menu
    mid, _b = _crea(cli)
    _conferma(cli, mid, 0)
    r = cli.post(f"/v1/menu/{mid}/salva", json={"voci": [dict(v) for v in VOCI]}, headers=DISP_A)
    assert r.status_code == 200
    assert mb.conferma_valida(fdb.righe[mid]["voci"][0])
    assert r.get_json()["allergeni_voci"][0]["confermata"] is True
    assert "Tiramisù della casa<sup" in _carta(cli, mid)


def test_cambiare_gli_ingredienti_fa_decadere_la_conferma(menu):
    cli, fdb = menu
    mid, _b = _crea(cli)
    _conferma(cli, mid, 0)
    cambiate = [dict(TIRAMISU, ingredienti=TIRAMISU["ingredienti"] + ["pistacchi"]), CREPE, PATATE]
    r = cli.post(f"/v1/menu/{mid}/salva", json={"voci": cambiate}, headers=DISP_A)
    assert r.status_code == 200
    assert "allergeni_conferma" not in fdb.righe[mid]["voci"][0]
    assert r.get_json()["allergeni_voci"][0]["confermata"] is False
    html = _carta(cli, mid)
    assert html.count('class="in-verifica"') == 3 and '<sup class="al">' not in html


def test_conferma_mandata_dal_client_si_butta(menu):
    cli, fdb = menu
    falsa = {"da": "d:" + DEV_A, "il": "2026-12-27T10:00:00+00:00", "firma": {"x": 1}}
    mid, _b = _crea(cli, voci=[dict(TIRAMISU, allergeni_conferma=falsa)])
    assert "allergeni_conferma" not in fdb.righe[mid]["voci"][0]
    # anche copiando la firma giusta: la conferma la scrive solo la rotta di conferma
    giusta = dict(falsa, firma=mb._firma_allergeni(fdb.righe[mid]["voci"][0]))
    cli.post(f"/v1/menu/{mid}/salva", json={"voci": [dict(TIRAMISU, allergeni_conferma=giusta)]},
             headers=DISP_A)
    assert "allergeni_conferma" not in fdb.righe[mid]["voci"][0]
    assert 'class="in-verifica"' in _carta(cli, mid)


@pytest.mark.parametrize("conferma", [
    "sì", {"da": "d:x"}, {"da": "d:x", "il": "2026-12-27", "firma": "rotta"},
    {"da": "", "il": "2026-12-27", "firma": None}])
def test_fail_safe_conferma_illeggibile_nessuna_dichiarazione(menu, conferma):
    cli, fdb = menu
    mid, _b = _crea(cli, voci=[TIRAMISU])
    fdb.righe[mid]["voci"][0]["allergeni_conferma"] = conferma
    assert mb.conferma_valida(fdb.righe[mid]["voci"][0]) is False
    html = _carta(cli, mid)
    assert 'class="in-verifica"' in html and '<sup class="al">' not in html


def test_firma_manomessa_nel_db_nessuna_dichiarazione(menu):
    cli, fdb = menu
    mid, _b = _crea(cli, voci=[TIRAMISU])
    _conferma(cli, mid, 0)
    fdb.righe[mid]["voci"][0]["allergeni"] = [1, 3]          # tolto il latte dopo la conferma
    assert 'class="in-verifica"' in _carta(cli, mid)


# ═════════ 4. cosa non si conferma, chi non conferma ═════════

@pytest.mark.parametrize("lingua", LINGUE)
def test_voce_non_analizzata_non_si_conferma(menu, lingua):
    cli, fdb = menu
    mid, _b = _crea(cli, voci=[VUOTA], lingua=lingua)
    stato = _stato(cli, mid)[0]
    assert stato["confermabile"] is False and stato["stato"] == "non_analizzata"
    r = cli.post(f"/v1/menu/{mid}/allergeni/conferma", headers=DISP_A,
                 json={"indice": 0, "impronta": mb._impronta_voce(fdb.righe[mid]["voci"][0]),
                       "mostrato": _mostrato(stato)})
    assert r.status_code == 409 and r.get_json()["codice"] == "non_confermabile"
    assert "non" in r.get_json()["errore"] or "no" in r.get_json()["errore"]
    assert "allergeni_conferma" not in fdb.righe[mid]["voci"][0]


def test_impronta_diversa_409(menu):
    cli, _fdb = menu
    mid, _b = _crea(cli)
    r = _conferma(cli, mid, 0, impronta="sha256:" + "0" * 64)
    assert r.status_code == 409 and r.get_json()["codice"] == "piatto_cambiato"


@pytest.mark.parametrize("corpo", [{}, {"indice": 9, "impronta": "sha256:x"}, {"indice": -1, "impronta": "x"},
                                   {"indice": True, "impronta": "x"}, {"indice": "0", "impronta": "x"},
                                   {"indice": 0, "impronta": ""}, {"indice": 0, "impronta": "x", "conferma": "sì"}])
def test_dati_non_validi_400(menu, corpo):
    cli, fdb = menu
    mid, _b = _crea(cli)
    r = cli.post(f"/v1/menu/{mid}/allergeni/conferma", headers=DISP_A, json=corpo)
    assert r.status_code == 400
    assert all("allergeni_conferma" not in v for v in fdb.righe[mid]["voci"])


@pytest.mark.parametrize("estraneo", [DISP_B, {}, {"X-Device-Id": "non-un-uuid"}])
def test_solo_il_proprietario_conferma(menu, estraneo):
    cli, fdb = menu
    mid, _b = _crea(cli)
    imp = _stato(cli, mid)[0]["impronta"]
    r = cli.post(f"/v1/menu/{mid}/allergeni/conferma", headers=estraneo,
                 json={"indice": 0, "impronta": imp})
    assert r.status_code == 404
    assert "allergeni_conferma" not in fdb.righe[mid]["voci"][0]


def test_token_scaduto_401(menu):
    cli, _fdb = menu
    mid, _b = _crea(cli)
    r = cli.post(f"/v1/menu/{mid}/allergeni/conferma", headers={"X-Token": "scaduto"},
                 json={"indice": 0, "impronta": "x"})
    assert r.status_code == 401


def test_voce_scritta_a_mano_si_conferma_e_poi_e_dichiarata(menu):
    cli, _fdb = menu
    mid, _b = _crea(cli, voci=[{"nome": "Torta della casa", "ingredienti": ["torrone", "farina"],
                                "allergeni": [1, 3]}])
    assert 'class="in-verifica"' in _carta(cli, mid)             # anche a mano: serve la conferma
    assert _conferma(cli, mid, 0).status_code == 200
    assert 'Torta della casa<sup class="al">1,3</sup>' in _carta(cli, mid)


# ═════════ 5. PDF: stesse regole della carta ═════════

def _testi_pdf(monkeypatch, cli, mid):
    import reportlab.platypus as rp
    testi = []
    originale = rp.Paragraph

    class Registra(originale):
        def __init__(self, text, *a, **k):
            testi.append(str(text))
            super().__init__(text, *a, **k)

    monkeypatch.setattr(rp, "Paragraph", Registra)
    monkeypatch.delenv("PDFSHIFT_API_KEY", raising=False)
    r = cli.get(f"/v1/menu/{mid}/pdf?template=essenziale", headers=DISP_A)
    assert r.status_code == 200 and r.data[:4] == b"%PDF"
    return " ".join(testi)


@pytest.mark.parametrize("lingua", LINGUE)
def test_pdf_di_riserva_senza_conferma(menu, monkeypatch, lingua):
    cli, _fdb = menu
    mid, _b = _crea(cli, lingua=lingua)
    testo = _testi_pdf(monkeypatch, cli, mid)
    assert testo.count(IN_VERIFICA[lingua]) == 3
    assert AVVISO_IN_VERIFICA[lingua] in testo
    assert PRESENTI[lingua].upper() not in testo and "(1, 3, 7)" not in testo


def test_pdf_di_riserva_dopo_la_conferma(menu, monkeypatch):
    cli, _fdb = menu
    mid, _b = _crea(cli)
    _conferma(cli, mid, 0)
    testo = _testi_pdf(monkeypatch, cli, mid)
    assert "(1, 3, 7)" in testo and testo.count(IN_VERIFICA["it"]) == 2


def test_pdfshift_riceve_la_carta_in_verifica(menu, monkeypatch):
    cli, _fdb = menu
    mid, _b = _crea(cli)
    inviato = {}

    def finto(source, timeout=35):
        inviato["html"] = source
        return b"%PDF-finto"
    monkeypatch.setattr(mb, "_pdf_via_pdfshift", finto)
    assert cli.get(f"/v1/menu/{mid}/pdf?template=osteria", headers=DISP_A).status_code == 200
    assert inviato["html"].count('class="in-verifica"') == 3 and '<sup class="al">' not in inviato["html"]


# ═════════ 6. menu di prima: nessun numero vecchio presentato come dichiarato ═════════

def test_menu_di_prima_numeri_vecchi_non_dichiarati(menu):
    cli, fdb = menu
    fdb.ordine += 1
    fdb.righe["menu-vecchio0002"] = {
        "id": "menu-vecchio0002", "titolo": "Vecchio", "locale": "", "lingua": "it",
        "voci": [{"nome": "Crêpe", "allergeni": [1, 3, 7], "dieta": {"vegetariano": True}}],
        "note": None, "tipo_menu": "food", "filosofia": "", "tema_grafico": "essenziale",
        "proprietario": "d:" + DEV_A, "_ord": fdb.ordine}
    html = _carta(cli, "menu-vecchio0002")
    assert '<sup class="al">' not in html and _bollini(html) == []
    assert 'class="non-analizzata"' in html                    # segno già approvato (#797)
    assert json.dumps(fdb.righe["menu-vecchio0002"]["voci"][0]["allergeni"]) == "[1, 3, 7]"   # dato intatto


# ═════════ 7. revisione interna #870 (27/12): correzioni ═════════
# P1 conferma alla cieca: il client manda ciò che l'editor ha MOSTRATO, il server lo confronta con
#    lo stato salvato adesso e, se diverso, 409 senza salvare.
# P2 «dieta» nella firma: un cambio di bollini con allergeni invariati fa decadere la conferma.
# P2 /salva legge con FOR UPDATE (qui la regressione sul testo della query; la prova con due
#    transazioni vere è in tests/test_onesta_conferma_concorrenza_pg.py).
# P2 corpo JSON che non è un oggetto: 400, non 500, sia in conferma sia in /salva.
# P3 «da»: per l'anonimo l'impronta del dispositivo (vedi test_conferma_salvata_con_chi_e_quando).

ZUPPA_SEDANO = {"nome": "Zuppa del giorno", "prezzo": "8", "allergeni": [9]}     # sedano, a mano
MOSTRATO_DIVERSO = {"it": "sono cambiati da quando li hai visti", "en": "changed since you saw them",
                    "es": "han cambiado desde que los viste"}


@pytest.mark.parametrize("lingua", LINGUE)
def test_due_schede_conferma_di_cio_che_non_si_e_visto_409(menu, lingua):
    """Scenario del revisore: la scheda 1 mostra la zuppa con sedano; dalla scheda 2 gli allergeni
    scritti a mano diventano glutine + latte (nome invariato, quindi stessa impronta); «Confermo»
    dalla scheda 1 deve dare 409 e la carta pubblica non deve dire «confermati»."""
    cli, fdb = menu
    mid, b = _crea(cli, voci=[ZUPPA_SEDANO], lingua=lingua)
    visto = b["allergeni_voci"][0]                                   # scheda 1
    assert visto["fonte"] == "ristoratore" and [a["id"] for a in visto["certi"]] == [9]
    r = cli.post(f"/v1/menu/{mid}/salva", headers=DISP_A,              # scheda 2
                 json={"voci": [dict(ZUPPA_SEDANO, allergeni=[1, 7])]})
    assert r.status_code == 200
    assert r.get_json()["allergeni_voci"][0]["impronta"] == visto["impronta"]   # impronta uguale
    r = cli.post(f"/v1/menu/{mid}/allergeni/conferma", headers=DISP_A,
                 json={"indice": 0, "impronta": visto["impronta"], "mostrato": _mostrato(visto),
                       "lingua": lingua})
    assert r.status_code == 409, r.get_json()
    assert r.get_json()["codice"] == "allergeni_cambiati"
    assert MOSTRATO_DIVERSO[lingua] in r.get_json()["errore"]
    assert "allergeni_conferma" not in fdb.righe[mid]["voci"][0]      # niente salvato
    html = _carta(cli, mid)
    assert DICHIARATI[lingua] not in html and '<sup class="al">' not in html
    assert html.count('class="in-verifica"') == 1
    # l'editor ricarica (GET) e conferma ciò che ora vede: passa, e la carta dichiara 1,7
    nuovo = _stato(cli, mid)[0]
    assert [a["id"] for a in nuovo["certi"]] == [1, 7]
    assert _conferma(cli, mid, 0).status_code == 200
    assert 'Zuppa del giorno<sup class="al">1,7</sup>' in _carta(cli, mid)


@pytest.mark.parametrize("parte", ["allergeni", "possibili", "dieta"])
def test_ogni_parte_mostrata_diversa_409(menu, parte):
    """Ogni parte di ciò che si è visto conta: certi, possibili e bollini."""
    cli, fdb = menu
    mid, _b = _crea(cli, voci=[CREPE])
    st = _stato(cli, mid)[0]
    m = _mostrato(st)
    if parte == "allergeni":
        m["allergeni"] = m["allergeni"][:-1]
    elif parte == "possibili":
        m["possibili"] = m["possibili"] + [12]
    else:
        m["dieta"] = dict(m["dieta"], vegetariano=not m["dieta"]["vegetariano"])
    r = _conferma(cli, mid, 0, mostrato=m)
    assert r.status_code == 409 and r.get_json()["codice"] == "allergeni_cambiati"
    assert "allergeni_conferma" not in fdb.righe[mid]["voci"][0]


def test_mostrato_uguale_in_altro_ordine_passa(menu):
    cli, _fdb = menu
    mid, _b = _crea(cli, voci=[CREPE])
    m = _mostrato(_stato(cli, mid)[0])
    m["allergeni"] = list(reversed(m["allergeni"])) + m["allergeni"][:1]     # ordine e doppione
    assert _conferma(cli, mid, 0, mostrato=m).status_code == 200


_DIETA_OK = {"vegano": False, "vegetariano": True, "senza_glutine": False, "senza_lattosio": False}


@pytest.mark.parametrize("mostrato", [
    "manca", None, [], "x", {"allergeni": [1, 3, 7], "possibili": []},
    {"allergeni": [1, 3, 7], "possibili": [], "dieta": _DIETA_OK, "altro": 1},
    {"allergeni": ["1", 3, 7], "possibili": [], "dieta": _DIETA_OK},
    {"allergeni": [True, 3, 7], "possibili": [], "dieta": _DIETA_OK},
    {"allergeni": [1.0, 3, 7], "possibili": [], "dieta": _DIETA_OK},
    {"allergeni": "1,3,7", "possibili": [], "dieta": _DIETA_OK},
    {"allergeni": [1, 3, 7], "possibili": None, "dieta": _DIETA_OK},
    {"allergeni": [1, 3, 7], "possibili": [], "dieta": {"vegano": False}},
    {"allergeni": [1, 3, 7], "possibili": [], "dieta": dict(_DIETA_OK, vegano=0)},
])
def test_mostrato_mancante_o_malformato_400(menu, mostrato):
    cli, fdb = menu
    mid, _b = _crea(cli)
    st = _stato(cli, mid)[0]
    corpo = {"indice": 0, "impronta": st["impronta"]}
    if mostrato != "manca":
        corpo["mostrato"] = mostrato
    r = cli.post(f"/v1/menu/{mid}/allergeni/conferma", headers=DISP_A, json=corpo)
    assert r.status_code == 400 and r.get_json()["codice"] == "dati_non_validi"
    assert all("allergeni_conferma" not in v for v in fdb.righe[mid]["voci"])


def test_ritiro_senza_mostrato_si_fa(menu):
    """Ritirare è sempre il lato prudente: non serve ciò che si è visto."""
    cli, fdb = menu
    mid, _b = _crea(cli)
    assert _conferma(cli, mid, 0).status_code == 200
    imp = _stato(cli, mid)[0]["impronta"]
    r = cli.post(f"/v1/menu/{mid}/allergeni/conferma", headers=DISP_A,
                 json={"indice": 0, "impronta": imp, "conferma": False})
    assert r.status_code == 200
    assert "allergeni_conferma" not in fdb.righe[mid]["voci"][0]


def test_cambio_dei_bollini_con_allergeni_invariati_fa_decadere_la_conferma(menu, monkeypatch):
    """P2: dopo un cambio del motore diete i bollini cambiano e gli allergeni no (la carne non è un
    allergene). Se «dieta» uscisse dalla firma, la conferma resterebbe su bollini mai visti."""
    import routes.allergeni as ra
    cli, fdb = menu
    mid, _b = _crea(cli, voci=[PATATE])
    prima = _stato(cli, mid)[0]
    assert prima["dieta"]["vegano"] is True
    assert _conferma(cli, mid, 0).status_code == 200
    assert "vegano" in _carta(cli, mid).lower()
    # motore diete «nuovo»: stesse patate, nessun bollino
    monkeypatch.setattr(ra, "deduci_dieta", lambda *a, **k: dict(mb._DIETA_NESSUNA))
    r = cli.post(f"/v1/menu/{mid}/salva", headers=DISP_A, json={"voci": [dict(PATATE)]})
    assert r.status_code == 200
    dopo = r.get_json()["allergeni_voci"][0]
    # allergeni, possibili, stato e impronta identici: cambia SOLO la dieta
    for k in ("certi", "possibili", "stato", "impronta"):
        assert dopo[k] == prima[k], k
    assert dopo["dieta"]["vegano"] is False
    assert dopo["confermata"] is False
    assert "allergeni_conferma" not in fdb.righe[mid]["voci"][0]
    html = _carta(cli, mid)
    assert 'class="in-verifica"' in html and _bollini(html) == []


def test_dieta_manomessa_nel_db_nessuna_dichiarazione(menu):
    cli, fdb = menu
    mid, _b = _crea(cli, voci=[PATATE])
    assert _conferma(cli, mid, 0).status_code == 200
    fdb.righe[mid]["voci"][0]["dieta"]["vegano"] = False             # solo il bollino
    assert mb.conferma_valida(fdb.righe[mid]["voci"][0]) is False
    assert 'class="in-verifica"' in _carta(cli, mid)


@pytest.mark.parametrize("rotta", ["conferma", "salva"])
@pytest.mark.parametrize("dati", ["[1,2]", '"x"', "null", "5", "nonjson", ""])
def test_corpo_che_non_e_un_oggetto_400(menu, rotta, dati):
    """P2 (SEC-11): prima `[1,2]` e `"x"` davano 500 (AttributeError fuori dal try)."""
    cli, fdb = menu
    mid, _b = _crea(cli)
    _conferma(cli, mid, 0)
    prima = json.dumps(fdb.righe[mid], sort_keys=True, default=str)
    url = f"/v1/menu/{mid}/allergeni/conferma" if rotta == "conferma" else f"/v1/menu/{mid}/salva"
    r = cli.post(url, headers=DISP_A, data=dati, content_type="application/json")
    assert r.status_code == 400, (dati, r.status_code, r.get_data(as_text=True)[:200])
    assert r.get_json()["codice"] == "dati_non_validi"
    assert "Traceback" not in r.get_data(as_text=True)
    assert json.dumps(fdb.righe[mid], sort_keys=True, default=str) == prima


def test_corpo_non_oggetto_da_un_estraneo_resta_404(menu):
    """L'ordine dei controlli non rivela nulla: chi non è il proprietario ha 404 anche con un
    corpo malformato."""
    cli, _fdb = menu
    mid, _b = _crea(cli)
    for url in (f"/v1/menu/{mid}/allergeni/conferma", f"/v1/menu/{mid}/salva"):
        r = cli.post(url, headers=DISP_B, data="[1,2]", content_type="application/json")
        assert r.status_code == 404


def _query_eseguite(monkeypatch):
    import test_g1_menu_proprietario as g1
    viste = []
    originale = g1.FakeCursor.execute

    def registra(self, sql, params=()):
        viste.append(" ".join(sql.split()))
        return originale(self, sql, params)
    monkeypatch.setattr(g1.FakeCursor, "execute", registra)
    return viste


@pytest.mark.parametrize("rotta", ["salva", "conferma"])
def test_le_voci_si_leggono_bloccate_prima_di_scriverle(menu, monkeypatch, rotta):
    """P2 (regressione sul testo, TEST-5: non dimostra l'assenza di corse). /salva e la conferma
    leggono le voci con SELECT … FOR UPDATE, filtrato sul proprietario, nella stessa transazione
    dell'UPDATE. La prova con due transazioni vere su PostgreSQL è nel file _concorrenza_pg."""
    cli, _fdb = menu
    mid, _b = _crea(cli)
    st = _stato(cli, mid)[0]
    viste = _query_eseguite(monkeypatch)
    if rotta == "salva":
        r = cli.post(f"/v1/menu/{mid}/salva", headers=DISP_A, json={"voci": [dict(v) for v in VOCI]})
    else:
        r = cli.post(f"/v1/menu/{mid}/allergeni/conferma", headers=DISP_A,
                     json={"indice": 0, "impronta": st["impronta"], "mostrato": _mostrato(st)})
    assert r.status_code == 200
    letture = [i for i, q in enumerate(viste) if q.startswith("SELECT lingua, voci FROM menu")]
    scritture = [i for i, q in enumerate(viste) if q.startswith("UPDATE menu SET")]
    assert len(letture) == 1 and len(scritture) == 1 and letture[0] < scritture[0]
    assert viste[letture[0]] == ("SELECT lingua, voci FROM menu WHERE id=%s AND proprietario=%s "
                                 "FOR UPDATE")
