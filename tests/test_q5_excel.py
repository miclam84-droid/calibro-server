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
                  "righe": [["Farina 0", "1.000", "0,80", "0,80"], ["Burro", "250", "9,50", "2,38"],
                            ["Totale", "", "", "3,18"]]}], tmp_path / "r.xlsx")
    ws = load_workbook(p)["Ricetta"]
    assert ws["B2"].value == 1000                         # '1.000' = mille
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
    ("30%", 0.30), ("12,5 %", 0.125), ("-3,5", -3.5), ("1.500", 1500.0), ("0.020", 0.02),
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
