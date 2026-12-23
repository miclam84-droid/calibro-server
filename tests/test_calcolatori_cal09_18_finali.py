"""#836, integrazioni finali chieste dal revisore (approvazione con riserva, 23/12):
1. NaN/infinito nelle percentuali annidate dello scalatore; 2. PAC del glucosio e del miele dichiarati
approssimazioni indicative; 3. «disciplinare STG» riferito solo al parametro del lievito;
4. statuto del CTMI anche nei testi che arrivano alla chat."""
import motore as M
import motore_gelato
import motore_panificazione as P
import regole_uniche as R


def test_1_scalatore_percentuale_annidata_nan():
    r = M.esegui("scalatore_impasto", {"peso_totale_g": 1000, "percentuali": {"acqua": float("nan"), "sale": 2}})
    assert r["errore"] == "«acqua» deve essere un numero finito (niente NaN o infinito)."
    assert "grammature" not in r


def test_1_scalatore_percentuale_annidata_infinito():
    r = M.esegui("scalatore_impasto", {"peso_totale_g": 1000, "percentuali": {"acqua": 65, "sale": float("inf")}})
    assert r["errore"] == "«sale» deve essere un numero finito (niente NaN o infinito)."
    assert "grammature" not in r


def test_2_pac_glucosio_e_miele_approssimazioni_indicative():
    g = motore_gelato.ZUCCHERI["sciroppo_glucosio"]
    assert "approssimazione indicativa" in g["provenienza"]["pac"]
    assert "potere riducente, non la massa molecolare" in g["nota"] and "composizione zuccherina" in g["nota"]
    m = motore_gelato.ZUCCHERI["miele"]
    assert "approssimazione indicativa" in m["provenienza"]["pac"] and "varia da miele a miele" in m["nota"]
    r = motore_gelato.progetta_gelato(mix_zuccheri={"saccarosio": 0.6, "sciroppo_glucosio": 0.2, "miele": 0.2})
    assert R.NOTA_PAC_APPROSSIMATO in r["mix_zuccheri"]["nota"] and R.NOTA_PAC_MIELE in r["mix_zuccheri"]["nota"]
    assert "approssimazione indicativa" in r["mix_zuccheri"]["provenienza"]["sciroppo_glucosio"]["pac"]


def test_3_stg_solo_per_il_lievito_non_certificazione():
    r = P.progetta("pizza_napoletana", 6, 250, ore_lievitazione=7, temp_ambiente=25)
    n = r["dosi"]["lievito_nota"]
    assert "riguarda solo questo parametro e non certifica che la pizza sia conforme" in n
    assert "non una certificazione di conformità" in r["fonte_parametri"]
    en = P.progetta("pizza_napoletana", 6, 250, ore_lievitazione=7, temp_ambiente=25, lang="en")
    assert "does not certify" in en["dosi"]["lievito_nota"]
    import grounding_bar_bakery as G
    assert "non una certificazione di conformità" in G.FORMULE_PANE["pizza napoletana"]["nota"]


def test_4_ctmi_dichiarato_anche_per_la_chat():
    frase = "crescita del lievito, non gas nell'impasto"
    import grounding_bar_bakery as G
    note = G.grounding_per_richiesta("una biga per la ciabatta", "panificazione")
    assert any(frase in n for n in note if n.startswith("LIEVITAZIONE"))
    for lang, atteso in (("it", "Modello operativo di riferimento"), ("en", "Operational reference model"),
                         ("es", "Modelo operativo de referencia")):
        r = M.esegui("q10_fermentazione", {"tempo_base_h": 4, "temp_ref_c": 24, "temp_reale_c": 16}, lang)
        assert atteso in r["fonte"], lang
    import meteo_lievitazione as ML
    for lang in ("en", "es"):
        ML_old = ML._meteo_corrente
        try:
            ML._meteo_corrente = lambda lat, lon: {"temp": 20.0, "umidita": 50, "weather_code": 0}
            f = ML.adatta_lievitazione(40.85, 14.27, 4, lang=lang)["fondamento"]
        finally:
            ML._meteo_corrente = ML_old
        assert "operational reference model" in f or "modelo operativo de referencia" in f
