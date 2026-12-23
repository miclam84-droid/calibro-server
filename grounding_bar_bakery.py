# grounding_bar_bakery.py
# Parametri per il contesto della chat. Dove c'è una fonte verificata è scritta accanto; il resto sono
# valori di mestiere. Le regole dei calcolatori (lievito, napoletana, diluizione) NON sono copiate qui:
# vengono da regole_uniche.py, la stessa fonte di calcolatori, planner e pagine (C3).
# Servono come ANCORA DI VERITÀ per il generatore: impediscono gli errori catastrofici che
# distruggono la credibilità B2B (segale al 60%, Negroni senza spumante).
# Michele (cocktail bar + bakery reali) può verificare/correggere questi valori sul campo.

# ── BAKERY: idratazione per tipo di farina (valori di mestiere, non verificati con la pagina) ──
# La segale NON sviluppa glutine, assorbe via pentosani: al 60% è "cemento" (errore trovato).
IDRATAZIONE_FARINA = {
    "segale":        {"min": 75, "max": 90, "nota": "La segale assorbe via pentosani, non glutine. Sotto il 70% è cemento. Controllare l'acidificazione (madre) per bloccare l'alfa-amilasi."},
    "grano integrale": {"min": 75, "max": 85, "nota": "La crusca taglia il glutine e assorbe per igroscopicità. Serve più acqua del bianco."},
    "integrale":     {"min": 75, "max": 85, "nota": "La crusca assorbe acqua: idratazione alta."},
    "semola":        {"min": 65, "max": 75, "nota": "Rimacinata di grano duro. Richiede autolisi prolungata."},
    "grano tenero forte": {"min": 70, "max": 85, "nota": "Farina di forza (W 280-350): regge idratazioni alte, lunghe lievitazioni."},
    "grano tenero debole": {"min": 55, "max": 60, "nota": "Farina debole (W 150-200): idratazione bassa, impasti diretti brevi."},
    "manitoba":      {"min": 70, "max": 80, "nota": "Farina di forza: alta idratazione, lievitazioni lunghe."},
    "00":            {"min": 58, "max": 65, "nota": "Farina 00 media: pizza/pane comune. Dipende dalla forza (W)."},
    "farro":         {"min": 65, "max": 75, "nota": "Glutine fragile: impastare poco, idratazione media-alta."},
}

# ── BAKERY: metodi di lievitazione ──
# Le DOSI di lievito vengono dalla regola unica (regole_uniche.dose_lievito_pct: stima di mestiere 0,3%
# per circa 8 h a 24 °C, adattata a ore e temperatura con il modello CTMI), con gli stessi tempi e le
# stesse temperature del planner (biga 16-18 h a 18 °C, poolish 12-16 h a 20 °C, frigo come il planner).
# Prima qui c'erano numeri a parte (biga 1%, poolish 0,1%, attribuiti a un manuale senza pagina): la chat
# diceva una cosa e il planner un'altra.
import regole_uniche as _RU
from motore_panificazione import _piano_fermentazione as _piano_planner


def _intervallo(fasi_a, fasi_b):
    a, b = sorted([_RU.dose_lievito_pct(fasi_a)["pct"], _RU.dose_lievito_pct(fasi_b)["pct"]])
    return f"{_dose_num(a)}-{_dose_num(b)}%"


def _dose_num(x):
    return f"{x:.2f}".rstrip("0").rstrip(".")


_T24 = _RU.T_RIFERIMENTO_C
_STIMA = ("lievito fresco; stima di mestiere della regola unica di Matter (modello operativo di riferimento: "
          "crescita del lievito, non gas nell'impasto), da tarare al banco")
METODI_LIEVITAZIONE = {
    "diretta":     {"tempo": f"2-4h a temperatura ambiente ({_T24:g}°C)",
                    "lievito": f"{_intervallo([(4, _T24)], [(2, _T24)])} {_STIMA}",
                    "nota": "Metodo veloce, meno aroma. Per pane comune same-day."},
    "biga":        {"tempo": "16-18h a 18°C",
                    "lievito": f"{_intervallo([(18, 18)], [(16, 18)])} sulla farina della biga (44-45% acqua; {_STIMA})",
                    "nota": "Pre-impasto secco italiano. A 24h/temp ambiente va in acidità acetica distruttiva."},
    "poolish":     {"tempo": f"12-16h a 20°C (o 1-2h a {_T24:g}°C con più lievito)",
                    "lievito": f"{_intervallo([(16, 20)], [(12, 20)])} a 12-16h, {_intervallo([(2, _T24)], [(1, _T24)])} a 1-2h ({_STIMA})",
                    "nota": "Pre-impasto liquido 1:1. Temperatura impasto finale 23-24°C."},
    "lievito madre": {"tempo": "8-24h secondo maturazione", "lievito": "rinfresco 1:1:0.5 (madre:farina:acqua)", "nota": "pH pre-impasto target 4.1-4.3. Tempi dipendono da forza e temperatura della madre."},
    "freddo":      {"tempo": f"24-72h in frigo a 4°C (con 2h a {_T24:g}°C prima e dopo, come il planner)",
                    "lievito": f"{_intervallo(_piano_planner(_T24, 72, 'diretto')[1], _piano_planner(_T24, 24, 'diretto')[1])} {_STIMA}",
                    "nota": "Maturazione lunga a freddo: massimo aroma e digeribilità (pizza contemporanea)."},
}

# ── BAKERY: formule madre (baker's percentage; valori di mestiere, non verificati con la pagina,
#    tranne la pizza napoletana che viene dal disciplinare STG in regole_uniche) ──
FORMULE_PANE = {
    "baguette":      {"formula": "farina 100%, acqua 65-68%, sale 2%, lievito 0.8-1% (o poolish)", "nota": "Poolish per aroma. Lame decise, forno 240°C con vapore."},
    "ciabatta":      {"formula": "farina 100%, acqua 75-85%, sale 2.2%, biga 30-40%", "nota": "Alta idratazione, impasto molle, pieghe non impastamento. Alveolatura aperta."},
    "pane comune":   {"formula": "farina 100%, acqua 62-68%, sale 2%, lievito 1.5-2%", "nota": "Pane quotidiano diretto. Cottura 220-230°C."},
    "focaccia":      {"formula": "farina 100%, acqua 70-80%, sale 2%, olio 5-8%, lievito 1%", "nota": "Alta idratazione, olio in impasto e superficie. Fossette e salamoia."},
    "sourdough":     {"formula": "farina 100%, acqua 75-85%, sale 2%, lievito madre 20%", "nota": "Stile San Francisco. Lievito madre liquido, lunga maturazione, crosta spessa."},
    "pane di segale": {"formula": "farina segale 100%, acqua 75-90%, sale 2%, madre acida", "nota": "Impasto denso e appiccicoso. L'acidità blocca l'alfa-amilasi. Cottura lunga a calore decrescente."},
    "coppia ferrarese": {"formula": "farina forte 100%, acqua 45-50%, sale 2%, strutto 5%, lievito", "nota": "Pasta dura, idratazione RIGIDA bassa. Forma a nastro attorcigliato."},
    "pane pugliese": {"formula": "semola rimacinata 100%, acqua 70-75%, sale 2%, madre", "nota": "Semola di grano duro, autolisi lunga, mollica gialla."},
    "brioche":       {"formula": "farina 100%, uova 50%, burro 50-60%, zucchero 12-15%, latte 20%, lievito", "nota": "Grande lievitato arricchito. Burro freddo incorporato a impasto sviluppato."},
    "croissant":     {"formula": "farina 100%, acqua 50%, burro tourage 50%, zucchero 10%, lievito", "nota": "Sfogliatura: 3 pieghe da 3. Burro plastico a 14-16°C. Lievitazione finale 26-28°C."},
    "panettone":     {"formula": "farina forte W380 100%, madre 30%, burro 25%, tuorli 25%, zucchero 25%, sospensione uvetta/canditi", "nota": "Doppio impasto, lievito madre, 2 giorni. Il grande lievitato più difficile."},
    "pane in cassetta": {"formula": "farina 100%, acqua 60-65%, latte 10%, burro 5%, zucchero 5%, lievito 2%", "nota": "Mollica fitta e soffice. Stampo chiuso per la forma regolare."},
    "grissini":      {"formula": "farina 100%, acqua 45-50%, olio 8-10%, sale 2%, lievito 1%", "nota": "Idratazione bassa, stirati sottili. Cottura secca e croccante."},
    "pane carasau":  {"formula": "semola 100%, acqua 45-50%, sale, lievito", "nota": "Sfoglia sottilissima sarda, doppia cottura, si separa in due dischi."},
    "bagel":         {"formula": "farina forte 100%, acqua 55-60%, sale 2%, malto 3%, lievito", "nota": "Bollitura in acqua+malto prima della cottura: crosta lucida e mollica gommosa."},
    "pretzel":       {"formula": "farina 100%, acqua 55-60%, burro 5%, sale, lievito", "nota": "Bagno in soluzione alcalina (soda) prima della cottura: crosta scura e sapore tipico."},
    # CAL12: dal disciplinare STG (regole_uniche.NAPOLETANA_STG), come il planner. Prima: W260-320,
    # acqua 58-62%, lievitazione 8-24h, senza fonte.
    "pizza napoletana": {"formula": (f"farina W {_RU.NAPOLETANA_STG['W']} 100%, acqua {_RU.NAPOLETANA_IDRATAZIONE:g}% "
                                     f"(1 l su 1,8 kg), sale {_RU.NAPOLETANA_SALE_PCT:g}-"
                                     f"{round(_RU.NAPOLETANA_STG['sale_g'][1] / _RU.NAPOLETANA_STG['farina_g'] * 100, 1):g}%, "
                                     f"lievito di birra {_RU.NAPOLETANA_LIEVITO_G_PER_LITRO:g} g per litro d'acqua "
                                     f"(circa {_RU.NAPOLETANA_LIEVITO_PCT_DERIVATO[0]:g}-{_RU.NAPOLETANA_LIEVITO_PCT_DERIVATO[1]:g}% "
                                     "sulla farina: conversione derivata)"),
                         "nota": ("Lievitazione 2h in massa + 4-6h in panetti da 180-250g, impasto a "
                                  f"{_RU.NAPOLETANA_STG['temp_impasto_c']:g}°C. Forno circa 485°C, 60-90s. "
                                  "Valori di riferimento del disciplinare STG (Reg. UE 97/2010) per questi parametri, "
                                  "non una certificazione di conformità della pizza.")},
    "pizza romana":  {"formula": "farina 100%, acqua 70-80%, olio 2-3%, sale 2%, lievito", "nota": "Alta idratazione, tonda sottile e croccante o in teglia. Lievitazione lunga."},
    "pizza in teglia": {"formula": "farina W300+ 100%, acqua 75-85%, olio 3%, sale 2.5%, lievito 0.3%", "nota": "Alta idratazione, lievitazione 24-48h freddo. Alveolatura aperta, croccante sotto."},
    "michetta":      {"formula": "farina forte 100%, acqua 48-52%, sale 2%, malto, lievito", "nota": "Rosetta lombarda: impasto duro, cava dentro. Lavorazione a stampo/soffiata."},
    "pane cafone":   {"formula": "farina 0/00 100%, acqua 65-70%, sale 2.5%, madre napoletana", "nota": "Pane napoletano a lievitazione naturale, crosta spessa, mollica alveolata."},
    "friselle":      {"formula": "semola/orzo 100%, acqua 50%, sale, lievito", "nota": "Pugliesi: biscottate (doppia cottura), si bagnano prima di condire."},
    "taralli":       {"formula": "farina 100%, vino bianco 25%, olio 25%, sale, semi finocchio", "nota": "Pugliesi: sbollentati poi cotti. Croccanti, da aperitivo."},
    "colomba":       {"formula": "come panettone ma forma a colomba, glassa mandorle+zucchero", "nota": "Grande lievitato pasquale. Doppio impasto, madre, canditi arancia."},
    "pandoro":       {"formula": "farina forte 100%, burro 45%, uova 40%, zucchero 30%, madre", "nota": "Sfogliato veronese a stella. Senza canditi, burro in sfoglia, vaniglia."},
}


# Errore trovato: Negroni sbagliato con "acqua frizzante" invece di spumante.
# CAL07: la diluizione per tecnica viene dalla tabella UNICA (regole_uniche.DILUIZIONE_TECNICA):
# riferimento orientativo, senza fonte verificata e senza attribuzione ad autori. Le chiavi qui sono
# le parole che l'utente può scrivere (build/throwing compresi), mappate sulle tecniche della tabella.
import regole_uniche as _R
_TECNICA_PAROLA = {"stirred": "stirred", "shaken": "shaken", "build": "built", "built": "built",
                   "throwing": "thrown", "thrown": "thrown"}
DILUIZIONE_TECNICA = {
    parola: {"valore": _R.diluizione_tecnica(tec), "nota": _R.NOTA_DILUIZIONE}
    for parola, tec in _TECNICA_PAROLA.items()
}

# ── BAR: temperatura di servizio ──
TEMP_SERVIZIO_DRINK = {
    "up":       {"min": -4, "max": 2, "nota": "Servito senza ghiaccio (coppa): freddissimo, -4/+2°C."},
    "rocks":    {"min": 2, "max": 6, "nota": "Sul ghiaccio: 2-6°C, si diluisce nel tempo."},
    "highball": {"min": 4, "max": 8, "nota": "Long drink: 4-8°C, servito con ghiaccio abbondante."},
}

# ── BAR: parametri tecnici avanzati (fonte: Dave Arnold, pratica professionale) ──
PARAMETRI_BAR = {
    "sciroppo semplice":   {"brix": "1:1 = ~50 Brix, 2:1 = ~65 Brix", "nota": "1:1 (zucchero:acqua) più versatile; 2:1 (rich) più stabile e denso, meno diluizione nel drink."},
    "carbonazione":        {"target": "2.5-4 volumi CO2 (30-55 psi a 4°C)", "nota": "Per drink alla spina/frizzanti. Più freddo = più CO2 disciolta. 3-4 volumi per un frizzante deciso."},
    "acidita drink":       {"target": "0.7-0.9% acidità titolabile nel drink finito", "nota": "Bilanciamento sour: il lime è ~6% acido, il limone ~5%. Un sour equilibrato chiude intorno a 0.8%."},
    "cordiale":            {"target": "acido citrico/malico 5-6% per simulare l'agrume, zucchero 50-66%", "nota": "Cordiale = agrume stabile e shelf-stable. Bilanciare acido e zucchero come il succo fresco."},
    "shrub":               {"target": "aceto 1:1 con frutta+zucchero, macerazione 2-7 giorni", "nota": "Conserva acida di frutta. L'aceto sostituisce parte dell'agrume."},
    "shake time":          {"target": "10-15 secondi di shake energico", "nota": "Tempo di shake per raffreddamento e diluizione ottimali. Oltre 15s non migliora, diluisce solo."},
}


# Fonte: IBA Official Cocktails. Le PROPORZIONI non sono copyright (sono dati/formule).
COCKTAIL_IBA = {
    "negroni":          {"ricetta": "30ml gin, 30ml vermouth rosso, 30ml bitter Campari", "tecnica": "stirred", "note": "Parti uguali 1:1:1. Guarnizione arancia."},
    "negroni sbagliato": {"ricetta": "30ml bitter Campari, 30ml vermouth rosso, 60ml spumante brut/prosecco", "tecnica": "build", "note": "IL NEGRONI SBAGLIATO HA SPUMANTE, NON ACQUA FRIZZANTE. Nato sostituendo il gin col prosecco."},
    "americano":        {"ricetta": "30ml Campari, 30ml vermouth rosso, spruzzo di soda", "tecnica": "build", "note": "L'Americano ha la soda; il Negroni sbagliato ha lo spumante. Non confonderli."},
    "martini":          {"ricetta": "60ml gin, 10ml vermouth dry", "tecnica": "stirred", "note": "Rapporto variabile fino a 6:1. Oliva o scorza di limone."},
    "manhattan":        {"ricetta": "50ml rye/bourbon, 20ml vermouth rosso, 2 dash Angostura", "tecnica": "stirred", "note": "Ciliegia."},
    "old fashioned":    {"ricetta": "45ml bourbon/rye, 1 zolletta zucchero, 2 dash Angostura", "tecnica": "build", "note": "Costruito sul ghiaccio, scorza d'arancia."},
    "daiquiri":         {"ricetta": "60ml rum bianco, 20ml succo lime, 15ml sciroppo zucchero", "tecnica": "shaken", "note": "Shaken. Fresco e bilanciato."},
    "margarita":        {"ricetta": "50ml tequila, 20ml Cointreau, 15ml succo lime", "tecnica": "shaken", "note": "Bordo sale opzionale."},
    "spritz":           {"ricetta": "60ml Aperol, 90ml prosecco, spruzzo soda", "tecnica": "build", "note": "3-2-1: prosecco-Aperol-soda. Fetta d'arancia."},
    "aperol spritz":    {"ricetta": "60ml Aperol, 90ml prosecco, spruzzo soda", "tecnica": "build", "note": "Servire con ghiaccio abbondante e arancia."},
    "boulevardier":     {"ricetta": "45ml bourbon, 30ml vermouth rosso, 30ml Campari", "tecnica": "stirred", "note": "Il Negroni col whisky. Scorza d'arancia o ciliegia."},
    "mojito":           {"ricetta": "45ml rum bianco, 30ml lime, 6 foglie menta, 2 cucchiaini zucchero, soda", "tecnica": "build", "note": "Pestare menta e zucchero delicatamente, mai stracciare le foglie."},
    "whisky sour":      {"ricetta": "45ml bourbon, 30ml succo limone, 15ml sciroppo zucchero, albume (opz.)", "tecnica": "shaken", "note": "Dry shake se con albume."},
    "cosmopolitan":     {"ricetta": "40ml vodka citron, 15ml Cointreau, 15ml lime, 30ml succo mirtillo rosso", "tecnica": "shaken", "note": "Scorza di limone flambé opzionale."},
    "espresso martini": {"ricetta": "50ml vodka, 30ml caffè espresso, 10ml sciroppo zucchero, 10ml liquore al caffè", "tecnica": "shaken", "note": "Espresso caldo fresco, shakerare forte per la schiuma."},
    "gin tonic":        {"ricetta": "50ml gin, 100-150ml tonica", "tecnica": "build", "note": "Ghiaccio abbondante, la tonica fredda. Guarnizione secondo le botaniche del gin."},
    "aviation":         {"ricetta": "45ml gin, 15ml maraschino, 15ml succo limone, 1 cucchiaino Crème de Violette", "tecnica": "shaken", "note": "Colore azzurro dalla violetta. Ciliegia."},
    "mai tai":          {"ricetta": "30ml rum ambrato, 30ml rum scuro, 15ml orange curaçao, 15ml orgeat, 30ml lime", "tecnica": "shaken", "note": "Menta e lime a guarnire. Bilanciamento agrume-mandorla."},
    "penicillin":       {"ricetta": "60ml scotch, 22ml lime, 22ml sciroppo miele-zenzero, float di scotch torbato", "tecnica": "shaken", "note": "Zenzero fresco nello sciroppo. Il torbato in superficie."},
    "paloma":           {"ricetta": "50ml tequila, 100ml soda al pompelmo, 15ml lime, pizzico sale", "tecnica": "build", "note": "Più bevuto della Margarita in Messico."},
    "french 75":        {"ricetta": "30ml gin, 15ml succo limone, 15ml sciroppo zucchero, 60ml champagne", "tecnica": "shaken+top", "note": "Shakerare gin/limone/zucchero, poi champagne. Flûte."},
    "bellini":          {"ricetta": "50ml purea di pesca bianca, 100ml prosecco", "tecnica": "build", "note": "Inventato all'Harry's Bar di Venezia. Pesca bianca fresca."},
    "moscow mule":      {"ricetta": "45ml vodka, 15ml lime, 120ml ginger beer", "tecnica": "build", "note": "Servito in tazza di rame. Ghiaccio abbondante."},
    "sidecar":          {"ricetta": "50ml cognac, 20ml Cointreau, 20ml succo limone", "tecnica": "shaken", "note": "Bordo zucchero opzionale."},
    "mint julep":       {"ricetta": "60ml bourbon, 4-5 foglie menta, 1 cucchiaino sciroppo zucchero, ghiaccio tritato", "tecnica": "build", "note": "Tazza di metallo ghiacciata, ghiaccio tritato a montagnetta."},
    "sazerac":          {"ricetta": "50ml rye, 1 zolletta zucchero, 2 dash Peychaud's, risciacquo di assenzio", "tecnica": "stirred", "note": "Bicchiere risciacquato con assenzio. Scorza di limone (non nel drink)."},
    "vieux carre":      {"ricetta": "30ml rye, 30ml cognac, 30ml vermouth rosso, 1 cucchiaino Benedictine, dash Peychaud+Angostura", "tecnica": "stirred", "note": "Cocktail di New Orleans, stratificato e complesso."},
    "tommy's margarita": {"ricetta": "45ml tequila, 22ml lime, 22ml agave", "tecnica": "shaken", "note": "Margarita senza triple sec, agave al posto. Più agrumata e pulita."},
    "clover club":      {"ricetta": "45ml gin, 15ml lampone, 15ml limone, albume", "tecnica": "shaken", "note": "Dry shake per la schiuma. Sciroppo di lampone fresco."},
    "last word":        {"ricetta": "22ml gin, 22ml Chartreuse verde, 22ml maraschino, 22ml lime", "tecnica": "shaken", "note": "Parti uguali, equilibrio erbaceo-agrumato."},
    "corpse reviver":   {"ricetta": "22ml gin, 22ml Cointreau, 22ml Lillet Blanc, 22ml limone, dash assenzio", "tecnica": "shaken", "note": "Corpse Reviver #2. Assenzio nel risciacquo."},
    "hemingway daiquiri": {"ricetta": "60ml rum, 15ml maraschino, 22ml lime, 15ml pompelmo", "tecnica": "shaken", "note": "Daiquiri senza zucchero, con pompelmo e maraschino."},
    "caipirinha":       {"ricetta": "60ml cachaça, mezzo lime a spicchi, 2 cucchiaini zucchero", "tecnica": "build", "note": "Pestare lime e zucchero. Ghiaccio tritato. Cocktail brasiliano."},
    "pisco sour":       {"ricetta": "60ml pisco, 22ml lime, 22ml sciroppo, albume, dash Angostura", "tecnica": "shaken", "note": "Dry shake. Angostura in gocce sulla schiuma."},
    "bramble":          {"ricetta": "50ml gin, 22ml limone, 12ml sciroppo, 15ml crème de mûre", "tecnica": "build", "note": "La mora (mûre) colata sopra il ghiaccio tritato, effetto sanguinello."},
    "dark n stormy":    {"ricetta": "60ml rum scuro, 100ml ginger beer, 10ml lime", "tecnica": "build", "note": "Il rum scuro galleggia sul ginger beer (la 'tempesta')."},
    "tom collins":      {"ricetta": "45ml gin, 30ml limone, 15ml sciroppo zucchero, soda", "tecnica": "build", "note": "Long drink dissetante. Ghiaccio e soda a completare."},
    "gimlet":           {"ricetta": "60ml gin, 15ml lime cordial", "tecnica": "shaken", "note": "Storicamente col lime cordial (Rose's). Secco e agrumato."},
    "bloody mary":      {"ricetta": "45ml vodka, 90ml succo pomodoro, 15ml limone, Worcestershire, Tabasco, sale, pepe", "tecnica": "build/roll", "note": "Speziato. Sedano a guarnire. Roll invece di shake per non schiumare."},
    "irish coffee":     {"ricetta": "40ml whiskey irlandese, caffè caldo, 1 cucchiaino zucchero, panna leggera", "tecnica": "build", "note": "Panna semi-montata galleggiante. Bere il caffè caldo attraverso la panna fredda."},
    "singapore sling":  {"ricetta": "30ml gin, 15ml cherry brandy, 7ml Cointreau, 7ml Benedictine, succo ananas, lime, granatina, Angostura", "tecnica": "shaken", "note": "Cocktail tiki complesso del Raffles Hotel."},
    "pina colada":      {"ricetta": "50ml rum bianco, 30ml crema di cocco, 90ml succo ananas", "tecnica": "blend", "note": "Frullato col ghiaccio. Cremoso e tropicale."},
    "zombie":           {"ricetta": "rum in blend (bianco/ambrato/scuro 151), lime, falernum, angostura, assenzio, granatina", "tecnica": "shaken", "note": "Tiki fortissimo. Max 2 per persona (regola storica)."},
    "grasshopper":      {"ricetta": "30ml crème de menthe, 30ml crème de cacao, 30ml panna", "tecnica": "shaken", "note": "Dessert cocktail cremoso alla menta."},
    "white lady":       {"ricetta": "40ml gin, 30ml Cointreau, 20ml limone", "tecnica": "shaken", "note": "Elegante e agrumato. Albume opzionale per la texture."},
    "rusty nail":       {"ricetta": "45ml scotch, 25ml Drambuie", "tecnica": "build", "note": "Semplice e forte. Sul ghiaccio, scorza di limone."},
    "b52":              {"ricetta": "20ml Kahlua, 20ml Baileys, 20ml Grand Marnier", "tecnica": "layer", "note": "Stratificato per densità: Kahlua sotto, poi Baileys, poi Grand Marnier."},
    "americano":        {"ricetta": "30ml Campari, 30ml vermouth rosso, spruzzo di soda", "tecnica": "build", "note": "L'Americano ha la SODA; il Negroni sbagliato ha lo spumante. Non confonderli."},
    "gin fizz":         {"ricetta": "45ml gin, 30ml limone, 10ml sciroppo zucchero, soda", "tecnica": "shaken+top", "note": "Shakerare senza soda, poi allungare. Effervescente e agrumato."},
    "ramos gin fizz":   {"ricetta": "45ml gin, panna, albume, limone, lime, zucchero, acqua di fiori d'arancio, soda", "tecnica": "shaken lungo", "note": "Shake lunghissimo (10-12 min tradizionale) per la texture soffice."},
    "vesper":           {"ricetta": "60ml gin, 15ml vodka, 7ml Lillet Blanc", "tecnica": "shaken", "note": "Il Martini di James Bond. Shakerato, scorza di limone."},
    "hanky panky":      {"ricetta": "45ml gin, 45ml vermouth rosso, 2 dash Fernet Branca", "tecnica": "stirred", "note": "Creato da Ada Coleman al Savoy. Il Fernet dà la nota amara."},
    "bijou":            {"ricetta": "30ml gin, 30ml Chartreuse verde, 30ml vermouth rosso, dash orange bitter", "tecnica": "stirred", "note": "Tre gioielli: gin/Chartreuse/vermouth. Complesso ed erbaceo."},
    "martinez":         {"ricetta": "45ml gin Old Tom, 30ml vermouth rosso, 1 cucchiaino maraschino, dash bitter", "tecnica": "stirred", "note": "L'antenato del Martini, più dolce."},
    "jungle bird":      {"ricetta": "45ml rum scuro, 15ml Campari, 45ml ananas, 15ml lime, 15ml sciroppo", "tecnica": "shaken", "note": "Tiki con l'amaro del Campari. Bilanciamento agrume-amaro-tropicale."},
    "paper plane":      {"ricetta": "22ml bourbon, 22ml Aperol, 22ml Amaro Nonino, 22ml limone", "tecnica": "shaken", "note": "Parti uguali moderno. Equilibrio amaro-agrumato."},
    "naked and famous": {"ricetta": "22ml mezcal, 22ml Chartreuse gialla, 22ml Aperol, 22ml lime", "tecnica": "shaken", "note": "Il mezcal affumicato bilanciato da erbe e agrume."},
    "gold rush":        {"ricetta": "60ml bourbon, 22ml limone, 22ml sciroppo di miele", "tecnica": "shaken", "note": "Whisky sour col miele. Rotondo e agrumato."},
    "bee's knees":      {"ricetta": "60ml gin, 22ml limone, 22ml sciroppo di miele", "tecnica": "shaken", "note": "Proibizionismo: il miele mascherava il gin di bassa qualità."},
    "southside":        {"ricetta": "60ml gin, 22ml limone, 22ml sciroppo, menta", "tecnica": "shaken", "note": "Come un Mojito col gin. Fresco ed erbaceo."},
    "brandy alexander": {"ricetta": "30ml cognac, 30ml crème de cacao, 30ml panna", "tecnica": "shaken", "note": "Dessert cremoso. Noce moscata grattugiata."},
    "sazerac":          {"ricetta": "50ml rye, 1 zolletta zucchero, 2 dash Peychaud's, risciacquo di assenzio", "tecnica": "stirred", "note": "Bicchiere risciacquato con assenzio. Scorza di limone (non nel drink)."},
    "sherry cobbler":   {"ricetta": "90ml sherry, 15ml sciroppo, frutta di stagione, ghiaccio tritato", "tecnica": "swizzle", "note": "Classico ottocentesco. Bassa gradazione, dissetante."},
}


# ── CUCINA: parametri critici (fonte: McGee "On Food and Cooking", Modernist Cuisine) ──
PARAMETRI_CUCINA = {
    "maillard":        {"temp": "140-165°C sulla superficie (asciutta)", "nota": "La reazione di doratura serve superficie ASCIUTTA + calore. Carne bagnata = grigia (l'acqua raffredda sotto 100°C)."},
    "brasatura":       {"temp": "liquido 70-90°C (mai bollire forte)", "tempo": "2-4h", "nota": "Il collagene si scioglie in gelatina da ~70°C. Bollore forte asciuga e stringe la carne."},
    "sottovuoto carne": {"temp": "manzo 54-56°C (medio), maiale 60-63°C", "nota": "Cottura di precisione. La texture dipende dal grado esatto: 54°C rosato, 60°C più cotto."},
    "emulsione":       {"temp": "sotto 60-65°C (le emulsioni calde si spaccano sopra)", "nota": "Maionese/olandese: aggiungere l'olio lentamente. Troppo veloce o troppo caldo = impazzisce."},
    "frittura":        {"temp": "170-180°C olio", "nota": "Sotto 160°C: unto e molle. Sopra 190°C: brucia fuori, crudo dentro. Termometro obbligatorio."},
    "risotto":         {"temp": "tostatura 2-3 min, mantecatura 55-60°C fuori dal fuoco", "tempo": "cottura 16-18 min", "nota": "Tostatura sigilla l'amido, mantecatura a fuoco spento per la cremosità (l'onda)."},
    "caramellizzazione cipolle": {"temp": "fuoco medio-basso, 30-45 min", "nota": "Lenta, non è Maillard: è degradazione degli zuccheri. Fretta = bruciate fuori, crude dentro."},
    "cottura pasta":   {"temp": "10g sale per litro, acqua abbondante", "nota": "1L acqua ogni 100g pasta. Sale ~1% dell'acqua. Al dente: cuore ancora leggermente sodo."},
    "gelatinizzazione amido": {"temp": "60-70°C l'amido assorbe acqua e gonfia", "nota": "Salse addensate con amido: sotto 60°C non addensa, la retrogradazione (raffreddamento) le rassoda."},
}



PARAMETRI_PASTICCERIA = {
    "crema pasticcera": {"coagulazione": "82-85°C (mai bollire, i tuorli stracciano)", "nota": "Tuorli+zucchero+amido+latte. La temperatura va controllata: sopra 85°C coagula male."},
    "crème anglaise":   {"coagulazione": "82-84°C (nappe)", "nota": "Senza amido, più delicata. Il test della nappe: vela il cucchiaio. Sopra 85°C impazzisce."},
    "caramello":        {"temp": "160-180°C (ambrato), 180-190°C (scuro)", "nota": "Zucchero secco o con acqua. Sopra 190°C amaro e bruciato. Attenzione alle ustioni."},
    "meringa italiana": {"sciroppo": "118-121°C sugli albumi in montata", "nota": "Sciroppo a palla morbida versato a filo. Stabile, per mousse e decori."},
    "meringa francese": {"zucchero": "50-60g per albume", "nota": "A crudo, albumi+zucchero. Cottura lenta 90-100°C per meringhe secche."},
    "pâte à choux":     {"temperatura": "cottura 180-200°C, mai aprire il forno", "nota": "Bignè: seccare l'impasto sul fuoco, poi uova. Il vapore gonfia, l'apertura del forno li sgonfia."},
    "temperaggio cioccolato": {"fondente": "fusione 45-50°C, raffredda 27-28°C, lavoro 31-32°C", "nota": "Curva di temperaggio fondente. Latte: 29-30°C. Bianco: 28-29°C. Per lucentezza e snap."},
    "pan di spagna":    {"montaggio": "uova+zucchero a 40°C montate a nastro", "nota": "Scaldare uova+zucchero a bagnomaria a 40°C, poi montare. Farina setacciata a mano."},
    "ganache":          {"ratio": "1:1 (cioccolato:panna) per glassa, 2:1 per tartufi", "nota": "Panna calda sul cioccolato, emulsione dal centro. Non superare 40°C."},
    "tiramisù":         {"temp": "mascarpone 18-20°C", "nota": "Savoiardi inzuppati nel caffè, crema mascarpone+tuorli montati."},
    "cannoli":          {"temp": "frittura scorza 180°C", "nota": "Ricotta di pecora scolata 12-24h, zucchero a velo. Riempire al momento per la croccantezza."},
    "sfogliatella":     {"temp": "cottura 200-220°C", "nota": "Sfoglia sottilissima tirata a mano, ripieno di semola/ricotta. Riccia o frolla."},
    "babà":             {"formula": "farina forte 100%, uova 60%, burro 30%, lievito, bagna al rum", "nota": "Grande lievitato napoletano. Impasto molto idratato e ricco, imbevuto di bagna al rum tiepida."},
    "pastiera":         {"temp": "cottura 160-180°C, 60-90 min", "nota": "Grano cotto, ricotta, canditi, fiori d'arancio. Pasqua napoletana. Riposo 2-3 giorni per amalgamare."},
    "gelato al pistacchio": {"target": "pasta pistacchio 8-12%, zuccheri 18-20%", "nota": "Pistacchio di Bronte puro, senza coloranti. Il verde vero è spento, non fluo."},
}



PARAMETRI_CAFFE = {
    "espresso":     {"dose": "18-20g in, 36-40g out (ratio 1:2)", "tempo": "25-30s", "temp": "90-96°C", "pressione": "9 bar", "nota": "Ratio 1:2 classico. Under-extraction se veloce/acido, over se lento/amaro."},
    "filtro":       {"ratio": "1:15-1:17 (60g caffè per litro)", "temp": "92-96°C", "estrazione": "18-22% TDS", "nota": "V60/Chemex. Macinatura media, fioritura 30-45s."},
    "cappuccino":   {"latte": "montatura microschiuma, 60-65°C max", "nota": "Mai scaldare il latte oltre 65°C (sa di bruciato, proteine denaturate). Microschiuma lucida."},
    "cold brew":    {"ratio": "1:8-1:10", "tempo": "12-18h a freddo", "nota": "Estrazione a freddo, meno acido e amaro. Macinatura grossa."},
    "moka":         {"temp": "acqua già calda, fuoco basso", "nota": "Non far bollire, togliere ai primi gorgoglii. Macinatura media-fine."},
}

# ── GELATERIA: bilanciamento mix (fonte: pratica gelateria professionale) ──
PARAMETRI_GELATO = {
    "gelato base":  {"zuccheri": "16-22%", "grassi": "6-10%", "solidi totali": "36-42%", "nota": "Bilanciamento: zuccheri abbassano il punto di congelamento, grassi danno cremosità."},
    "sorbetto":     {"zuccheri": "26-32%", "frutta": "40-60%", "nota": "Niente latte. Più zucchero del gelato per compensare l'assenza di grassi (struttura)."},
    "mantecatura":  {"temp": "-8 a -10°C in uscita", "nota": "Overrun 20-40% (aria incorporata). Servizio a -12/-14°C."},
    "pac":          {"target": "potere anticongelante bilanciato", "nota": "Il PAC (Potere Anti-Congelante) degli zuccheri determina la morbidezza. Saccarosio=100, destrosio=190, fruttosio=190."},
}


# ── ABBINAMENTI ingredienti bar/bakery (colma i buchi del grafo Ahn: whisky=0, vermouth=3...) ──
# Fonte: pratica di mixology e panificazione professionale.
ABBINAMENTI_INGREDIENTI = {
    "whisky": "agrumi (limone, arancia), miele, zenzero, mela, ciliegia, vermouth, caffè, cioccolato fondente, torba/affumicato, chiodi di garofano, cannella.",
    "whiskey": "agrumi, miele, zenzero, mela, ciliegia, vermouth, caffè, spezie dolci.",
    "vermouth": "gin, whisky, Campari/bitter, agrumi, oliva, erbe aromatiche, soda, prosecco.",
    "gin": "tonica, agrumi, ginepro, cetriolo, basilico, vermouth, sambuco, cardamomo, lime.",
    "rum": "lime, menta, cocco, ananas, zucchero di canna, zenzero, caffè, cannella, vaniglia.",
    "tequila": "lime, pompelmo, agave, peperoncino, sale, arancia, pomodoro.",
    "vodka": "agrumi, mirtillo rosso, pomodoro, caffè, pepe, zenzero (neutra: si sposa con tutto).",
    "campari": "vermouth, arancia, gin, prosecco, pompelmo, soda.",
    "lievito madre": "farine (grano, segale, farro), acqua, sale, tempo. Aroma: acidità lattica/acetica, note di nocciola e crosta.",
    "segale": "kummel/carvi, coriandolo, finocchio, miele, frutta secca, formaggi stagionati, salumi.",
    "lime": "rum, tequila, gin, menta, cocco, coriandolo, peperoncino, zenzero, soda.",
    "vermouth rosso": "gin, whisky, Campari, arancia, ciliegia, chinotto.",
    "amaro": "caffè, cioccolato, arancia, panna, soda, agrumi canditi.",
    "caffè": "cioccolato, vaniglia, caramello, nocciola, cardamomo, cannella, latte, rum, whisky.",
    "bourbon": "vaniglia, caramello, mais, ciliegia, arancia, menta, miele, cioccolato, pesca, noce pecan, zenzero.",
    "cognac": "arancia, uva, prugna, vaniglia, cioccolato, caffè, noce, fico.",
    "aperol": "prosecco, arancia, pompelmo, soda, erbe amare.",
    "prosecco": "pesca (Bellini), Aperol, fragola, agrumi, sambuco.",
    "pistacchio": "cioccolato bianco, lampone, rosa, cardamomo, miele, limone, panna, mandorla, arancia.",
    "mandorla": "ciliegia, albicocca, cioccolato, arancia, vaniglia, miele, pesca, fico.",
    "nocciola": "cioccolato, caffè, banana, vaniglia, caramello, pera.",
    "vaniglia": "cioccolato, caramello, frutti rossi, caffè, rum, pera, banana, mela.",
    "miele": "limone, zenzero, timo, noci, formaggi stagionati, whisky, castagna, lavanda.",
    "farro": "funghi, castagne, zucca, verdure a foglia, formaggi, brodo.",
    "malto": "birra, caramello, cioccolato, caffè, nocciola (nota tostata dei lievitati e distillati).",
}


# ── SOMMELIER: servizio e uso del vino (NON produzione - per chi lo SERVE e abbina) ──
SOMMELIER_VINO = {
    "temperatura servizio": "Spumante/Champagne 6-8°C · Bianco leggero 8-10°C · Bianco strutturato 10-12°C · Rosato 10-12°C · Rosso giovane 14-16°C · Rosso strutturato (Barolo, Amarone) 16-18°C · Passiti/dolci 8-10°C. Servire più freddo del punto ideale: si scalda nel bicchiere.",
    "decantazione": "Rossi giovani tannici: decantare 1-2h per ossigenare e ammorbidire. Rossi molto vecchi: decantare solo per separare il sedimento, poco prima di servire (l'ossigeno li spegne).",
    "abbinamento": "Per CONCORDANZA (piatto delicato-vino delicato) o CONTRASTO (grasso-acidità, dolce-sapido). Tannino taglia il grasso (rosso+carne). Bollicine sgrassano (fritto+spumante). Dolce con dolce (dessert+passito). MAI vino tannico su pesce (sa di metallo).",
    "ordine di servizio": "Bianchi prima dei rossi, giovani prima dei vecchi, secchi prima dei dolci, leggeri prima degli strutturati. Il vino successivo non deve far rimpiangere il precedente.",
    "calice": "Il calice giusto concentra gli aromi: ballon ampio per rossi strutturati, tulipano per bianchi, flûte per bollicine (mantiene il perlage).",
}

# ── MIXOLOGY: come i distillati si comportano nel drink (per chi MISCELA, non distilla) ──
DISTILLATI_USO = {
    "gin": "Base botanica: nel drink porta ginepro + le sue botaniche. Sta col vermouth (Martini/Negroni), tonica, agrumi. ABV 40-47%: regge la diluizione.",
    "whisky": "Nel drink porta note di cereale, legno, a volte torba. Bourbon=vaniglia/dolce (Old Fashioned, sour); rye=speziato (Manhattan, Sazerac); scotch torbato=affumicato (Penicillin, Rob Roy).",
    "rum": "Bianco per drink freschi (Daiquiri, Mojito); ambrato/scuro per drink strutturati (Mai Tai, Dark'n'Stormy). Zuccheri residui variabili: assaggiare prima di bilanciare.",
    "tequila": "Blanco per drink freschi (Margarita, Paloma); reposado/añejo per sipping o Old Fashioned di agave. Note vegetali/agave.",
    "vermouth": "NON è solo un modificatore: è un ingrediente. Rosso (dolce) per Negroni/Manhattan; dry per Martini. Va conservato in frigo dopo l'apertura (è vino, ossida).",
}


def grounding_per_richiesta(richiesta, disciplina):
    """Restituisce i parametri VERI pertinenti alla richiesta, da iniettare nel prompt del generatore
    come ancora di verità. Impedisce gli errori catastrofici (segale 60%, Negroni senza spumante)."""
    r = (richiesta or "").lower()
    d = (disciplina or "").lower()
    note = []
    # BAKERY: rilevo il tipo di farina
    if d in ("panificazione", "pasticceria") or any(w in r for w in ("pane", "pizza", "focaccia", "impasto", "lievitat")):
        for farina, par in IDRATAZIONE_FARINA.items():
            if farina in r:
                note.append(f"IDRATAZIONE {farina.upper()}: {par['min']}-{par['max']}%. {par['nota']}")
        for metodo, par in METODI_LIEVITAZIONE.items():
            if metodo in r:
                note.append(f"LIEVITAZIONE {metodo.upper()}: {par['tempo']}, {par['lievito']}. {par['nota']}")
        for pane, par in FORMULE_PANE.items():
            if pane in r:
                note.append(f"FORMULA {pane.upper()}: {par['formula']}. {par['nota']}")
    # PASTICCERIA
    if d == "pasticceria" or any(w in r for w in ("crema", "crème", "caramello", "meringa", "cioccolato", "ganache", "choux", "bignè", "pan di spagna", "temperaggio")):
        for nome, par in PARAMETRI_PASTICCERIA.items():
            if any(w in r for w in nome.split()) or nome in r:
                _dett = " · ".join(f"{k}: {v}" for k, v in par.items() if k != "nota")
                note.append(f"{nome.upper()}: {_dett}. {par['nota']}")
    # CUCINA
    if d == "cucina" or any(w in r for w in ("brasato", "risotto", "maionese", "sottovuoto", "frittura", "carne", "arrosto", "salsa")):
        _cucina_alias = {"brasato": "brasatura", "friggere": "frittura", "fritto": "frittura",
                         "maionese": "emulsione", "olandese": "emulsione", "cipolle": "caramellizzazione cipolle",
                         "pasta": "cottura pasta", "amido": "gelatinizzazione amido"}
        for _al, _target in _cucina_alias.items():
            if _al in r and _target in PARAMETRI_CUCINA:
                par = PARAMETRI_CUCINA[_target]
                _dett = " · ".join(f"{k}: {v}" for k, v in par.items() if k != "nota")
                note.append(f"{_target.upper()}: {_dett}. {par['nota']}")
        for nome, par in PARAMETRI_CUCINA.items():
            if nome in r or nome.split()[0] in r:
                _dett = " · ".join(f"{k}: {v}" for k, v in par.items() if k != "nota")
                _n = f"{nome.upper()}: {_dett}. {par['nota']}"
                if _n not in note:
                    note.append(_n)
    # BAR: rilevo il cocktail o la tecnica
    if d == "bar" or any(w in r for w in ("cocktail", "drink", "negroni", "spritz", "martini", "daiquiri")):
        for nome, par in COCKTAIL_IBA.items():
            if nome in r:
                note.append(f"COCKTAIL {nome.upper()} (IBA): {par['ricetta']}. Tecnica: {par['tecnica']}. {par['note']}")
        for tecnica, par in DILUIZIONE_TECNICA.items():
            if tecnica in r:
                note.append(f"DILUIZIONE {tecnica.upper()}: ~{par['valore']}% (orientativo). {par['nota']}")
        for par_nome, par in PARAMETRI_BAR.items():
            if any(w in r for w in par_nome.split()):
                _v = par.get("brix") or par.get("target") or ""
                note.append(f"{par_nome.upper()}: {_v}. {par['nota']}")
    # CAFFETTERIA
    if d in ("caffetteria", "bar") or any(w in r for w in ("caffè", "caffe", "espresso", "cappuccino", "cold brew", "moka")):
        for nome, par in PARAMETRI_CAFFE.items():
            if nome in r:
                _dett = " · ".join(f"{k}: {v}" for k, v in par.items() if k != "nota")
                note.append(f"CAFFÈ {nome.upper()}: {_dett}. {par['nota']}")
    # GELATERIA
    if d == "gelateria" or any(w in r for w in ("gelato", "sorbetto", "mantecatura")):
        for nome, par in PARAMETRI_GELATO.items():
            if nome in r or (nome == "gelato base" and "gelato" in r):
                _dett = " · ".join(f"{k}: {v}" for k, v in par.items() if k != "nota")
                note.append(f"GELATO {nome.upper()}: {_dett}. {par['nota']}")
    # ABBINAMENTI ingredienti bar/bakery (colma i buchi del grafo Ahn su whisky, vermouth, ecc.)
    for ing, abb in ABBINAMENTI_INGREDIENTI.items():
        if ing in r:
            note.append(f"ABBINAMENTI {ing.upper()}: {abb}")
    # SOMMELIER: servizio e uso del vino (per chi serve/abbina, non produce)
    if d == "vino" or any(w in r for w in ("servo", "servire", "abbino", "abbinamento", "decant", "calice", "temperatura vino", "che vino")):
        for k, v in SOMMELIER_VINO.items():
            if any(w in r for w in k.split()) or k in r:
                note.append(f"VINO {k.upper()}: {v}")
    # MIXOLOGY: come i distillati si comportano nel drink (per chi miscela)
    if d == "bar" or any(w in r for w in ("cocktail", "drink", "distillato", "miscela")):
        for dist, uso in DISTILLATI_USO.items():
            if dist in r:
                note.append(f"USO {dist.upper()} NEL DRINK: {uso}")
    return note
