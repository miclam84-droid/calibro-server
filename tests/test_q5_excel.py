"""Q5 (approvato dal revisore 16/12): gli Excel generati dalla chat salvano i
numeri come numeri veri e, quando la struttura e' riconoscibile, scrivono
formule che ricalcolano (costo €/ml, costo porzione, totali, riepilogo
agganciato al foglio di dettaglio). Struttura non riconosciuta = numeri senza
formula. Caso reale: «Excel costo per drink di Gin Tonic, Negroni, Spritz»."""
import io
import shutil
import subprocess

import pytest
from openpyxl import load_workbook

import generatore_file as GF

FONTE = "stima su prezzo medio di mercato"
INTEST = ["Drink", "Ingrediente", "Dose (ml)", "Formato bottiglia (ml)",
          "Prezzo bottiglia (€)", "Costo €/ml", "Costo porzione (€)", "Fonte"]
# come lo manda il modello (schema 'fogli' del tool genera_file in ai.py): tutto stringhe
RIGHE = [
    ["Gin Tonic", "Gin", "50", "700", "14,00", "0,020", "1,00", FONTE],
    ["Gin Tonic", "Acqua tonica", "125", "1000", "1,50", "0,0015", "0,19", FONTE],
    ["Gin Tonic", "Guarnizione (lime)", "", "", "", "", "0,15", FONTE],
    ["Gin Tonic", "Totale", "", "", "", "", "1,34", ""],
    ["Negroni", "Gin", "30", "700", "14,00", "0,020", "0,60", FONTE],
    ["Negroni", "Vermouth rosso", "30", "750", "9,00", "0,012", "0,36", FONTE],
    ["Negroni", "Bitter", "30", "700", "13,00", "0,019", "0,56", FONTE],
    ["Negroni", "Guarnizione (arancia)", "", "", "", "", "0,15", FONTE],
    ["Negroni", "Totale", "", "", "", "", "1,67", ""],
    ["Spritz", "Aperol", "60", "700", "11,00", "0,016", "0,94", FONTE],
    ["Spritz", "Prosecco", "90", "750", "5,00", "0,0067", "0,60", FONTE],
    ["Spritz", "Soda", "30", "1000", "0,60", "0,0006", "0,02", FONTE],
    ["Spritz", "Guarnizione (arancia)", "", "", "", "", "0,15", FONTE],
    ["Spritz", "Totale", "", "", "", "", "1,71", ""],
]
RIEPILOGO = {"nome": "Riepilogo",
             "intestazioni": ["Drink", "Costo totale (€)", "Prezzo vendita (€)", "Food cost %"],
             "righe": [["Gin Tonic", "1,34 €", "10,00 €", "13%"],
                       ["Negroni", "1,67 €", "10,00 €", "17%"],
                       ["Spritz", "1,71 €", "8,00 €", "21%"]]}
FOGLI = [{"nome": "Costo per drink", "intestazioni": INTEST, "righe": RIGHE}, RIEPILOGO]
RIGHE_TOTALE = {"Gin Tonic": 5, "Negroni": 10, "Spritz": 15}
ATTESI = {"Gin Tonic": 1.34, "Negroni": 1.67, "Spritz": 1.71}


def _genera(fogli, percorso):
    buf, mime, ext = GF.genera("excel", "Costo per drink", fogli)
    assert ext == "xlsx"
    percorso.write_bytes(buf.getvalue())
    return percorso


@pytest.fixture
def xlsx(tmp_path):
    return _genera(FOGLI, tmp_path / "drink.xlsx")


def test_numeri_veri_e_testo_resta_testo(xlsx):
    ws = load_workbook(xlsx)["Costo per drink"]
    # Dose, formato, prezzo: numeri veri (non '50', '14,00')
    assert ws["C2"].value == 50 and isinstance(ws["C2"].value, (int, float))
    assert ws["D2"].value == 700
    assert ws["E2"].value == pytest.approx(14.0)
    assert ws["E13"].value == pytest.approx(0.60)
    assert ws["G4"].value == pytest.approx(0.15)          # guarnizione: numero senza formula
    # nessuna cella della tabella e' un numero travestito da testo
    for riga in ws.iter_rows(min_row=2, min_col=3, max_col=7):
        for c in riga:
            assert not (isinstance(c.value, str) and not c.value.startswith("=")), c.coordinate
    # il testo resta testo
    assert ws["A2"].value == "Gin Tonic" and ws["B3"].value == "Acqua tonica"
    assert ws["H2"].value == FONTE and ws["B5"].value == "Totale"
    # formato di visualizzazione: euro con due decimali
    assert "€" in ws["E2"].number_format and "0.00" in ws["E2"].number_format
    assert ws["C2"].number_format == "General"


def test_formule_presenti_e_corrette(xlsx):
    ws = load_workbook(xlsx)["Costo per drink"]
    assert ws["F2"].value == "=E2/D2"            # costo €/ml = prezzo / formato
    assert ws["G2"].value == "=C2*F2"            # costo porzione = dose × costo €/ml
    assert ws["F12"].value == "=E12/D12" and ws["G12"].value == "=C12*F12"
    assert ws["G5"].value == "=SUM(G2:G4)"
    assert ws["G10"].value == "=SUM(G6:G9)"
    assert ws["G15"].value == "=SUM(G11:G14)"
    rie = load_workbook(xlsx)["Riepilogo"]
    for r, drink in enumerate(["Gin Tonic", "Negroni", "Spritz"], start=2):
        assert rie[f"B{r}"].value == f"='Costo per drink'!G{RIGHE_TOTALE[drink]}"
        assert rie[f"C{r}"].value in (10, 8)                 # prezzo di vendita: input
        assert rie[f"D{r}"].value == f"=B{r}/C{r}"           # food cost %
        assert "%" in rie[f"D{r}"].number_format


def test_valori_calcolati_attesi(xlsx):
    """Valori in cache (quelli che vede un'anteprima senza ricalcolo)."""
    wb = load_workbook(xlsx, data_only=True)
    ws, rie = wb["Costo per drink"], wb["Riepilogo"]
    for drink, riga in RIGHE_TOTALE.items():
        assert round(ws[f"G{riga}"].value, 2) == ATTESI[drink]
    for r, drink in enumerate(["Gin Tonic", "Negroni", "Spritz"], start=2):
        assert round(rie[f"B{r}"].value, 2) == ATTESI[drink]
    assert ws["F2"].value == pytest.approx(0.02)
    assert rie["D2"].value == pytest.approx(1.3375 / 10)


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice non disponibile")
def test_ricalcolo_vero_cambiando_un_prezzo(tmp_path, xlsx):
    """Cambio il prezzo del gin da 14 a 28 €: costo porzione, totali e riepilogo seguono."""
    wb = load_workbook(xlsx)
    wb["Costo per drink"]["E2"] = 28
    wb["Riepilogo"]["C4"] = 16
    modificato = tmp_path / "modificato.xlsx"
    wb.save(modificato)
    out = tmp_path / "out"
    subprocess.run(["soffice", "--headless", "--convert-to", "xlsx", "--outdir", str(out),
                    str(modificato)], check=True, capture_output=True, timeout=180)
    wb2 = load_workbook(out / "modificato.xlsx", data_only=True)
    ws, rie = wb2["Costo per drink"], wb2["Riepilogo"]
    assert ws["G2"].value == pytest.approx(2.0)                 # 50 ml × 28/700
    assert ws["G5"].value == pytest.approx(2.3375)              # 2 + 0,1875 + 0,15
    assert ws["G10"].value == pytest.approx(1.667142857, abs=1e-6)   # Negroni invariato
    assert rie["B2"].value == pytest.approx(2.3375)
    assert rie["D2"].value == pytest.approx(0.23375)
    assert rie["D4"].value == pytest.approx(1.710857143 / 16, abs=1e-6)


def test_riepilogo_senza_righe_totale_usa_sumif(tmp_path):
    righe = [r for r in RIGHE if r[1] != "Totale"]
    fogli = [{"nome": "Dettaglio", "intestazioni": INTEST, "righe": righe},
             {"nome": "Riepilogo", "intestazioni": ["Drink", "Costo drink (€)"],
              "righe": [["Gin Tonic", "1,34"], ["Negroni", "1,67"], ["Spritz", "1,71"]]}]
    p = _genera(fogli, tmp_path / "s.xlsx")
    rie = load_workbook(p)["Riepilogo"]
    assert rie["B2"].value == "=SUMIF('Dettaglio'!$A$2:$A$12,A2,'Dettaglio'!$G$2:$G$12)"
    val = load_workbook(p, data_only=True)["Riepilogo"]
    assert [round(val[f"B{r}"].value, 2) for r in (2, 3, 4)] == [1.34, 1.67, 1.71]


def test_struttura_non_riconosciuta_niente_formule(tmp_path):
    """Se i conti del modello non tornano con nessuna formula nota, solo numeri."""
    righe = [["Gin", "50", "700", "14,00", "0,90"],
             ["Tonica", "125", "1000", "1,50", "0,40"]]
    p = _genera([{"nome": "X", "intestazioni": ["Voce", "Dose (ml)", "Formato (ml)",
                                                  "Prezzo bottiglia (€)", "Costo porzione (€)"],
                  "righe": righe}], tmp_path / "x.xlsx")
    ws = load_workbook(p)["X"]
    assert ws["E2"].value == pytest.approx(0.90) and ws["E3"].value == pytest.approx(0.40)
    assert not any(isinstance(c.value, str) and c.value.startswith("=")
                   for riga in ws.iter_rows() for c in riga)


def test_food_cost_al_kg_in_grammi(tmp_path):
    p = _genera([{"nome": "Ricetta", "intestazioni": ["Ingrediente", "Grammi", "Prezzo €/kg", "Costo (€)"],
                  "righe": [["Farina 0", "1.000", "0,80", "0,80"], ["Burro", "250,5", "9,50", "2,38"],
                            ["Totale", "", "", "3,18"]]}], tmp_path / "r.xlsx")
    ws = load_workbook(p)["Ricetta"]
    # '1.000' = mille perche' la stessa colonna usa la virgola decimale ('250,5'):
    # da solo sarebbe ambiguo (revisore 17/12, punto 3; vedi test_r3_*)
    assert ws["B2"].value == 1000
    assert ws["D2"].value == "=B2*C2/1000" and ws["D3"].value == "=B3*C3/1000"
    assert ws["D4"].value == "=SUM(D2:D3)"


def test_codici_restano_testo(tmp_path):
    p = _genera([{"nome": "Listino", "intestazioni": ["Codice", "Articolo", "Lotto", "Prezzo"],
                  "righe": [["00123", "Gin", "2024", "14,00"], ["123", "Tonica", "77", "1,50"]]}],
                tmp_path / "c.xlsx")
    ws = load_workbook(p)["Listino"]
    assert ws["A2"].value == "00123" and ws["A3"].value == "123"
    assert ws["C2"].value == "2024"
    assert ws["D2"].value == pytest.approx(14.0)


@pytest.mark.parametrize("testo,atteso", [
    ("14,00", 14.0), ("0,020", 0.02), ("1.234,56 €", 1234.56), ("€ 0,60", 0.6),
    ("30%", 0.30), ("12,5 %", 0.125), ("-3,5", -3.5), ("1.500.000", 1500000.0), ("0.020", 0.02),
    ("1.50", 1.5), ("1 000", 1000.0), ("7", 7.0),
])
def test_parsing_numeri_italiani(testo, atteso):
    assert GF._a_numero(testo)[0] == pytest.approx(atteso)


@pytest.mark.parametrize("testo", ["Gin", "007", "12/2026", "18-20", "1,2,3", "3 pz", "", "€", "4006381333931"])
def test_testo_non_diventa_numero(testo):
    assert GF._a_numero(testo) is None


def test_file_valido_anche_senza_intestazioni():
    buf, _, _ = GF.genera("excel", "x", [{"nome": "A", "intestazioni": [], "righe": [["a", "1,5"]]}])
    ws = load_workbook(io.BytesIO(buf.getvalue()))["A"]
    assert ws["A1"].value == "a" and ws["B1"].value == pytest.approx(1.5)


# ───────────── Correzioni chieste dal revisore (17/12) ─────────────
# 1) mai correggere in silenzio un valore del modello: riga coerente = formula,
#    riga non coerente = valore originale, senza formula, SEGNALATO (giallo,
#    commento, colonna «Controllo»);
# 2) legenda con i conteggi per tipo; i totali dicono se includono righe non verificate;
# 3) '1.500' / '1,500' sono ambigui: numero solo con contesto inequivocabile nella colonna;
# 4) colonne riconosciute in modo ambiguo: numeri veri senza formule.

GIALLO = "FFFFF2CC"


def _col_controllo(ws):
    for c in ws[1]:
        if c.value == "Controllo":
            return c.column_letter
    return None


def _testi(ws):
    return [c.value for riga in ws.iter_rows() for c in riga if isinstance(c.value, str)]


def _ha_formula(c):
    return isinstance(c.value, str) and c.value.startswith("=")


def _riga_sbagliata():
    """Caso reale con UNA riga sbagliata dal modello: costo porzione della tonica
    0,90 invece di 0,19 (125 ml × 1,50/1000 = 0,1875). Il totale del modello e'
    coerente con i SUOI numeri: 1,00 + 0,90 + 0,15 = 2,05."""
    righe = [list(r) for r in RIGHE]
    righe[1][6] = "0,90"
    righe[3][6] = "2,05"
    rie = {"nome": "Riepilogo", "intestazioni": RIEPILOGO["intestazioni"],
           "righe": [["Gin Tonic", "2,05 €", "10,00 €", "21%"]] + RIEPILOGO["righe"][1:]}
    return [{"nome": "Costo per drink", "intestazioni": INTEST, "righe": righe}, rie]


def test_r1_riga_sbagliata_resta_originale_e_segnalata(tmp_path):
    p = _genera(_riga_sbagliata(), tmp_path / "s.xlsx")
    ws = load_workbook(p)["Costo per drink"]
    # la riga sbagliata NON prende il valore della formula: resta 0,90, senza formula
    assert ws["G3"].value == pytest.approx(0.90)
    assert ws["G3"].fill.fgColor.rgb == GIALLO
    assert ws["G3"].comment is not None and "non coerente" in ws["G3"].comment.text
    assert "da controllare" in ws["G3"].comment.text
    col = _col_controllo(ws)
    assert col and "da verificare" in ws[f"{col}3"].value
    # le righe coerenti restano formule
    assert ws["G2"].value == "=C2*F2" and ws["G6"].value == "=C6*F6"
    assert ws[f"{col}2"].value.startswith("ok")


def test_r1_niente_regola_uno_su_quattro(tmp_path):
    """Due righe sbagliate su tre: prima nessuna formula (o la correzione silenziosa),
    ora formula sulla riga giusta e segnalazione sulle due sbagliate."""
    righe = [["Gin", "50", "700", "14,00", "1,00"],
             ["Tonica", "125", "1000", "1,50", "0,90"],
             ["Vermouth", "30", "750", "9,00", "0,99"]]
    p = _genera([{"nome": "X", "intestazioni": ["Voce", "Dose (ml)", "Formato (ml)",
                                                  "Prezzo bottiglia (€)", "Costo porzione (€)"],
                  "righe": righe}], tmp_path / "x.xlsx")
    ws = load_workbook(p)["X"]
    assert ws["E2"].value == "=B2*D2/C2"
    assert ws["E3"].value == pytest.approx(0.90) and ws["E4"].value == pytest.approx(0.99)
    assert ws["E3"].fill.fgColor.rgb == GIALLO and ws["E4"].fill.fgColor.rgb == GIALLO


def test_r1_nessuna_riga_torna_tutte_segnalate(tmp_path):
    righe = [["Gin", "50", "700", "14,00", "0,90"],
             ["Tonica", "125", "1000", "1,50", "0,40"]]
    p = _genera([{"nome": "X", "intestazioni": ["Voce", "Dose (ml)", "Formato (ml)",
                                                  "Prezzo bottiglia (€)", "Costo porzione (€)"],
                  "righe": righe}], tmp_path / "x.xlsx")
    ws = load_workbook(p)["X"]
    assert ws["E2"].value == pytest.approx(0.90) and ws["E3"].value == pytest.approx(0.40)
    assert ws["E2"].fill.fgColor.rgb == GIALLO and ws["E3"].fill.fgColor.rgb == GIALLO


def test_r2_legenda_con_conteggi(tmp_path):
    p = _genera(_riga_sbagliata(), tmp_path / "s.xlsx")
    ws = load_workbook(p)["Costo per drink"]
    testi = _testi(ws)
    assert any(t.startswith("Legenda") for t in testi)
    # 8 costi €/ml + 7 costi porzione coerenti + 3 totali = 18 formule; 1 da verificare;
    # 3 guarnizioni senza dose = non verificabili
    assert any("Calcolati con formula: 18" in t for t in testi), testi
    assert any("Da verificare (giallo): 1" in t for t in testi), testi
    assert any("Non verificabili (grigio): 3" in t for t in testi), testi
    assert any("Totali" in t and "comprese" in t for t in testi), testi


def test_r2_totali_dicono_cosa_includono(tmp_path):
    p = _genera(_riga_sbagliata(), tmp_path / "s.xlsx")
    wb = load_workbook(p)
    ws, rie = wb["Costo per drink"], wb["Riepilogo"]
    col = _col_controllo(ws)
    # il totale Gin Tonic resta una SOMMA (aggiornabile) ma dice che include la riga da verificare
    assert ws["G5"].value == "=SUM(G2:G4)"
    assert "include" in ws[f"{col}5"].value and "da verificare" in ws[f"{col}5"].value
    assert "non verificabil" in ws[f"{col}5"].value          # anche la guarnizione, detta
    assert ws["G5"].comment is not None and "da verificare" in ws["G5"].comment.text
    # Negroni: nessuna riga sbagliata, ma la guarnizione non e' verificabile e lo dice
    assert "non verificabil" in ws[f"{col}10"].value
    # il riepilogo eredita l'avviso
    rcol = _col_controllo(rie)
    assert rie["B2"].value == "='Costo per drink'!G5"
    assert "da verificare" in rie[f"{rcol}2"].value
    assert "da verificare" not in rie[f"{rcol}3"].value
    assert any("di questi includono valori in giallo o grigio" in t for t in _testi(rie))


def test_r2_caso_pulito_nessun_giallo(xlsx):
    ws = load_workbook(xlsx)["Costo per drink"]
    # nella tabella (righe 1-15) nessun giallo; il giallo compare solo nella chiave della legenda
    assert not any(c.fill.fgColor.rgb == GIALLO for riga in ws.iter_rows(max_row=15) for c in riga)
    assert any("Da verificare (giallo): 0" in t for t in _testi(ws))


@pytest.mark.parametrize("testo", ["1.500", "1,500", "12.250 €", "-1.500"])
def test_r3_punto_o_virgola_con_tre_cifre_ambiguo_senza_contesto(testo):
    assert GF._a_numero(testo) is None


@pytest.mark.parametrize("colonna,atteso", [
    (["1.500", "0,80"], 1500.0),          # virgola decimale altrove: convenzione italiana
    (["1.500", "1.500.000"], 1500.0),     # piu' gruppi di migliaia
    (["1.500", "1.500,50"], 1500.0),
    (["1,500", "0,80"], 1.5),
    (["1.500", "0.80"], 1.5),             # punto decimale altrove: convenzione inglese
    (["1.500", "1,234.50"], 1.5),
])
def test_r3_contesto_inequivocabile_converte(tmp_path, colonna, atteso):
    p = _genera([{"nome": "C", "intestazioni": ["Voce", "Valore"],
                  "righe": [["a", colonna[0]], ["b", colonna[1]]]}], tmp_path / "c.xlsx")
    ws = load_workbook(p)["C"]
    assert ws["B2"].value == pytest.approx(atteso)


@pytest.mark.parametrize("colonna", [["1.500", "250"], ["1.500", "0,80", "0.80"]])
def test_r3_senza_contesto_resta_testo_e_segnalato(tmp_path, colonna):
    p = _genera([{"nome": "C", "intestazioni": ["Voce", "Valore"],
                  "righe": [[str(i), v] for i, v in enumerate(colonna)]}], tmp_path / "c.xlsx")
    ws = load_workbook(p)["C"]
    assert ws["B2"].value == "1.500"
    assert ws["B2"].fill.fgColor.rgb == GIALLO
    assert ws["B2"].comment is not None and "ambiguo" in ws["B2"].comment.text
    assert "1500 oppure 1,5" in ws["B2"].comment.text
    col = _col_controllo(ws)
    assert col and "da verificare" in ws[f"{col}2"].value


def test_r3_grammi_ambigui_niente_formula_sulla_riga(tmp_path):
    p = _genera([{"nome": "Ricetta", "intestazioni": ["Ingrediente", "Grammi", "Prezzo €/kg", "Costo (€)"],
                  "righe": [["Farina 0", "1.000", "0,80", "0,80"], ["Burro", "250", "9,50", "2,38"]]}],
                tmp_path / "r.xlsx")
    ws = load_workbook(p)["Ricetta"]
    assert ws["B2"].value == "1.000"                       # ambiguo: testo segnalato
    assert ws["D2"].value == pytest.approx(0.80)          # nessuna formula su un input incerto
    assert ws["D3"].value == "=B3*C3/1000"


def test_r4_intestazione_con_due_ruoli_niente_formule(tmp_path):
    intest = ["Voce", "Dose (ml)", "Formato (ml)", "Prezzo vendita / acquisto (€)", "Costo porzione (€)"]
    righe = [["Gin", "50", "700", "14,00", "1,00"], ["Tonica", "125", "1000", "1,50", "0,19"]]
    p = _genera([{"nome": "X", "intestazioni": intest, "righe": righe}], tmp_path / "x.xlsx")
    ws = load_workbook(p)["X"]
    assert ws["E2"].value == pytest.approx(1.00) and ws["D2"].value == pytest.approx(14.0)
    assert not any(_ha_formula(c) for riga in ws.iter_rows() for c in riga)
    assert any("Prezzo vendita / acquisto" in t and "senza formule" in t for t in _testi(ws))


def test_r4_due_colonne_per_lo_stesso_ruolo_niente_formule(tmp_path):
    intest = ["Voce", "Dose (ml)", "Formato (ml)", "Prezzo bottiglia (€)",
              "Costo porzione (€)", "Costo con IVA (€)"]
    righe = [["Gin", "50", "700", "14,00", "1,00", "1,22"],
             ["Tonica", "125", "1000", "1,50", "0,19", "0,23"],
             ["Totale", "", "", "", "1,19", "1,45"]]
    p = _genera([{"nome": "X", "intestazioni": intest, "righe": righe}], tmp_path / "x.xlsx")
    ws = load_workbook(p)["X"]
    for c in ("E", "F"):
        for r in (2, 3, 4):
            assert not _ha_formula(ws[f"{c}{r}"]), f"{c}{r}"
            assert isinstance(ws[f"{c}{r}"].value, (int, float))


def test_r4_ruoli_ambigui_unita():
    assert GF._ruolo("Prezzo vendita / acquisto (€)") is None
    assert GF._ruolo("Costo €/ml o €/l") is None
    assert GF._ruolo("Quantità confezione") is None
    # i casi chiari restano riconosciuti
    assert GF._ruolo("Prezzo bottiglia (€)") == "P"
    assert GF._ruolo("Prezzo acquisto €/kg") == "PKG"
    assert GF._ruolo("Food cost % sul prezzo di vendita") == "FC"


@pytest.mark.skipif(not shutil.which("soffice"), reason="LibreOffice non disponibile")
def test_r1_ricalcolo_vero_con_riga_sbagliata(tmp_path):
    """Ricalcolo vero con LibreOffice: cambio il prezzo del gin. La riga sbagliata
    resta 0,90 (valore del modello, segnalato), il resto segue le formule."""
    p = _genera(_riga_sbagliata(), tmp_path / "s.xlsx")
    wb = load_workbook(p)
    wb["Costo per drink"]["E2"] = 28
    modificato = tmp_path / "modificato.xlsx"
    wb.save(modificato)
    out = tmp_path / "out"
    subprocess.run(["soffice", "--headless", "--convert-to", "xlsx", "--outdir", str(out),
                    str(modificato)], check=True, capture_output=True, timeout=180)
    wb2 = load_workbook(out / "modificato.xlsx", data_only=True)
    ws, rie = wb2["Costo per drink"], wb2["Riepilogo"]
    assert ws["G2"].value == pytest.approx(2.0)
    assert ws["G3"].value == pytest.approx(0.90)                 # resta il valore del modello
    assert ws["G5"].value == pytest.approx(3.05)                 # 2,00 + 0,90 + 0,15
    assert rie["B2"].value == pytest.approx(3.05)
    assert ws["G3"].fill.fgColor.rgb == GIALLO                   # la segnalazione sopravvive
