"""LOTTO 13 (giro 23/12) — Laboratorio del pomodoro, nel browser vero (412×915).

Prima:
- sotto «Pomodoro» il sottotitolo era la «caratteristica» della prima varietà che ne aveva una
  (il Piennolo): la descrizione di una varietà presentata come quella dell'ingrediente;
- il carattere dai composti diceva «caldo–speziato e fresco–erbaceo insieme» (caldo medio, fresco
  alto: regola #44), mentre la tabella del confronto scriveva «aroma caldo: basso» leggendo
  proprieta.aroma_caldo = 2, una stima senza fonte (il profilo in alto quell'asse lo nasconde già).
Dopo: nessun sottotitolo preso da una varietà; nel confronto aroma caldo/fresco vengono dal carattere
dei composti (fascia, con la nota che lo dice), la stima senza fonte non si usa; senza carattere
resta la regola di prima (stima = fascia in corsivo).
Dati del pomodoro come nella GET pubblica /v1/profilo-gusto/pomodoro del 23/12. API finte nel browser."""
import pytest

from test_laboratorio_unico import API, _pagina, browser, server  # noqa: F401  (fixture)

GUSTO_POMODORO = {
    "nome": "pomodoro", "trovato": True,
    "aroma": {"carattere": {"caldo": "medio", "fresco": "alto", "sintesi": "entrambi"},
              "note_concrete": [{"composto": "(Z)-3-esenale", "nota": "verde", "ruolo": "firma"}],
              "catena": "composto identificato → nota associata → profilo derivato → percezione effettiva",
              "fonte": "Derivato dai composti aromatici del dataset Matter."},
    "proprieta": {"acido": 2.9, "aroma_caldo": 2, "aroma_fresco": 7, "dolce": 1.6, "umami": 3.7},
    "proprieta_meta": {"acido": {"fonte": "CIQUAL 2025 (ANSES) #20345", "stato": "corretto"},
                       "dolce": {"fonte": "USDA FDC 170457", "stato": "derivato"},
                       "umami": {"fonte": "glutammato — FSANZ2003", "stato": "derivato"}},
}
INGR_CON_VARIETA = dict(API["/v1/ingrediente/pomodoro"], varieta=[
    {"id": "v1", "nome": "Pomodoro del Piennolo del Vesuvio DOP", "caratteristica": "A grappolo, buccia spessa"},
    {"id": "v2", "nome": "San Marzano", "caratteristica": ""},
])
BASILICO = {"nome": "basilico", "proprieta": {"aroma_caldo": 4, "dolce": 1.0},
            "proprieta_meta": {"dolce": {"fonte": "USDA FDC"}}}   # niente carattere: resta la stima


def _righe(pg):
    righe = pg.evaluate("""Array.from(document.querySelectorAll('.cf-tab tbody tr')).map(function(r){
        return Array.from(r.children).map(function(c){ return [c.textContent, c.className]; }); })""")
    return {r[0][0]: r for r in righe}


def test_sottotitolo_non_viene_dalla_prima_varieta(browser, server):  # noqa: F811
    ctx, pg, reg = _pagina(browser, server, "/lab/pomodoro",
                           api={"/v1/ingrediente/pomodoro": INGR_CON_VARIETA,
                                "/v1/profilo-gusto/pomodoro": GUSTO_POMODORO})
    try:
        pg.wait_for_selector(".lab-hero")
        testa = pg.inner_text(".lab-hero")
        assert "A grappolo" not in testa, testa
        assert pg.query_selector(".lab-binom") is None
        assert reg["errori"] == [], reg["errori"]
    finally:
        ctx.close()


def test_confronto_aroma_dal_carattere_non_dalla_stima(browser, server):  # noqa: F811
    ctx, pg, reg = _pagina(browser, server, "/lab/pomodoro",
                           api={"/v1/profilo-gusto/pomodoro": GUSTO_POMODORO,
                                "/v1/profilo-gusto/basilico": BASILICO})
    try:
        pg.wait_for_selector("#cf-b")
        corpo = pg.inner_text("main")
        assert "caldo–speziato e fresco–erbaceo insieme" in corpo      # il carattere in alto resta
        pg.fill("#cf-b", "basilico")
        pg.click("#cf-go")
        pg.wait_for_selector(".cf-card .cf-tab")
        per_asse = _righe(pg)
        # pomodoro: fascia del carattere (medio / alto), non «basso» dalla stima aroma_caldo = 2
        assert per_asse["caldo–speziato"][1] == ["medio", "car"], per_asse["caldo–speziato"]
        assert per_asse["fresco–erbaceo"][1] == ["alto", "car"], per_asse["fresco–erbaceo"]
        # basilico senza carattere: la stima resta una fascia in corsivo, come prima
        assert per_asse["caldo–speziato"][2] == ["medio", "est"]
        assert per_asse["fresco–erbaceo"][2][0] == "—"
        # gli assi con fonte restano numeri
        assert per_asse["umami"][1] == ["3.7", ""]
        card = pg.inner_text(".cf-card")
        assert "carattere ricavato dai composti" in card
        assert "In corsivo le stime" in card
        # salvataggio: niente numero inventato per l'asse dal carattere
        pg.click("#cf-salva")
        pg.wait_for_function("document.getElementById('cf-salva').textContent.indexOf('✓')>=0")
        prof = {r["asse"]: r for r in reg["post"][0]["stato_output"]["profilo_sensoriale"]}
        assert prof["aroma_caldo"]["a"] is None and prof["aroma_caldo"]["a_carattere"] == "medio"
        assert prof["aroma_caldo"]["b"] == 4 and prof["aroma_caldo"]["b_stima"] is True
        assert reg["errori"] == [], reg["errori"]
    finally:
        ctx.close()
