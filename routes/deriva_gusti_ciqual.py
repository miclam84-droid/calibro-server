# ============================================================
# DERIVA-GUSTI-CIQUAL — pipeline del gusto DERIVATO da composizione (CIQUAL 2025, ANSES)
# Fratello di deriva_gusti.py (USDA). Porta dolce/salato/grasso/ACIDO dei comuni da
# 'stimato' (AI) a 'derivato' (da misura europea). CIQUAL dà anche gli acidi organici,
# quindi aggiunge l'asse ACIDO che USDA non copre — taggato "da acidi organici, non pH".
# DRY-RUN di default; con ?esegui=1 scrive fill-only in transazione con backup.
# Match CURATO a mano (il match automatico su CIQUAL sbaglia ~50%: ciliegia->pomodoro,
# burro->fagiolo, miele->melone). Dati locali: data/ciqual2025_norm.csv (niente rete).
# Fonte obbligatoria da licenza Open Licence ANSES: "Anses. 2025. Ciqual..."
# Oltre agli assi del gusto persiste anche il PANNELLO nutrizionale (dd["nutrienti"]/
# ["nutrienti_meta"], fill-only) con i SOLI campi che la tabella CIQUAL normalizzata
# contiene davvero — vedi _pannello_nutrienti() per quali e perché.
# ============================================================
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
import os
import csv
import json

from flask import Blueprint, request, jsonify
from routes.deriva_gusti import _interp, _ESCLUDI

bp_gusti_ciqual = Blueprint("deriva_gusti_ciqual", __name__)

FORMULA_VER = "ciqual-v1"
FONTE = "CIQUAL 2025 (ANSES)"

# --- Curve (misura per 100g -> asse 0-10). Le prime tre identiche a USDA (stesse unità);
#     ACIDO: curva su acidi organici g/100g, ancorata alla definizione delle scale
#     (pomodoro~3, yogurt~6, limone~8/9). È un PROXY: gli acidi organici non sono il pH. ---
_DOLCE = [(0, 0), (5, 3), (12, 5), (30, 7), (60, 9), (80, 10)]            # zuccheri g
_SALATO = [(5, 0), (50, 1), (200, 3), (500, 5), (1500, 7), (5000, 9), (15000, 10)]  # sodio mg
_GRASSO = [(0, 0), (3, 2), (10, 4), (20, 6), (35, 8), (60, 10)]            # grasso g
_ACIDO = [(0, 0), (0.15, 1), (0.5, 3), (1.0, 5.5), (2.5, 7), (5.0, 8.5), (8.0, 10)]  # acidi org. g

_CSV = os.path.join(os.path.dirname(__file__), "..", "data", "ciqual2025_norm.csv")
# Campi del PANNELLO nutrizionale completo (etichetta EU 1169/2011) assenti dalla
# tabella normalizzata storica: energia/proteine/carboidrati/fibre/grassi saturi.
# Estratti dal CIQUAL 2025 completo (Table Ciqual 2025 ENG), normalizzati (virgola->punto,
# "-"/traces/"< X" -> mancante). File SEPARATO: non tocca ciqual2025_norm.csv (gusti),
# si aggancia in join per alim_code. Fonte: ANSES, 2025, CIQUAL (Licence Ouverte 2.0 / CC BY 4.0).
_CSV_EXTRA = os.path.join(os.path.dirname(__file__), "..", "data", "ciqual2025_nutr_extra.csv")
_TBL = None


def _tabella():
    """Carica (una volta) la tabella CIQUAL normalizzata: {alim_code: {misure}}.
    I 4 assi del gusto (zuccheri/grasso/sodio/acidi) vengono dal CSV storico, INVARIATO.
    I 5 campi extra del pannello (energia/proteine/carboidrati/fibre/grassi_saturi) sono
    aggiunti in join dal file completo, solo sui code gia' presenti: nessun effetto sui gusti."""
    global _TBL
    if _TBL is not None:
        return _TBL
    _TBL = {}
    try:
        with open(_CSV, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                try:
                    code = int(float(r["alim_code"]))
                except (ValueError, TypeError, KeyError):
                    continue

                def fl(k):
                    v = (r.get(k) or "").strip()
                    if v in ("", "nan", "None"):
                        return None
                    try:
                        return float(v)
                    except ValueError:
                        return None

                _TBL[code] = {
                    "nome": r.get("nome_eng", ""),
                    "zuccheri": fl("zuccheri_g"),
                    "grasso": fl("grasso_g"),
                    "sodio": fl("sodio_mg"),
                    "acidi": fl("acidi_organici_g"),
                }
    except FileNotFoundError:
        _TBL = {}
    # Join additivo del pannello completo (fill dei 5 campi mancanti), SOLO sui code gia'
    # caricati dal CSV gusti. Un code presente solo nell'extra viene ignorato.
    try:
        with open(_CSV_EXTRA, encoding="utf-8") as f:
            for r in csv.DictReader(f):
                try:
                    code = int(float(r["alim_code"]))
                except (ValueError, TypeError, KeyError):
                    continue
                base = _TBL.get(code)
                if base is None:
                    continue

                def fe(k):
                    v = (r.get(k) or "").strip()
                    if v in ("", "nan", "None"):
                        return None
                    try:
                        return float(v)
                    except ValueError:
                        return None

                base["energia"] = fe("energia_kcal")
                base["proteine"] = fe("proteine_g")
                base["carboidrati"] = fe("carboidrati_g")
                base["fibre"] = fe("fibre_g")
                base["grassi_saturi"] = fe("grassi_saturi_g")
    except FileNotFoundError:
        pass
    return _TBL


# --- Match CURATO ingrediente italiano -> alim_code CIQUAL (forma base cruda, verificata a mano) ---
_MATCH = {
    # --- ONDATA 12 (cluster alto-uso, 08/12) — maiale/salumi, formaggi, legumi, frutta.
    #     alim_code CIQUAL 2025 verificato a mano sul nome_eng. Forme cotte -> record cotto
    #     corrispondente (arrosto/griglia/bollito), forme crude/base -> record raw. Esclusi senza
    #     match pulito: maiale fresco (generico ambiguo), lardo di colonnata (grasso puro curato,
    #     il backfat raw darebbe salato falso), mortadella/nduja (nessun record CIQUAL), tofu
    #     (nessun record), fagiolo crudo (seme crudo ambiguo), pisello del sud/cowpea, bergamotto,
    #     cherimoya, litchi (solo sciroppato), scorze (ondata aromi, non gusto). I nodi IGP/DOP
    #     (arancia rossa IGP, lardo IGP, mortadella IGP) sono già saltati da _ESCLUDI.
    #   maiale/salumi
    "maiale (lombo)": 28302,              # Pork, loin, raw
    "guancia di maiale": 28471,           # Pork, jowl, rind less, raw (guancia fresca)
    "maiale stagionato": 28812,           # Dry-cured ham
    "maiale arrosto": 28301,              # Pork, roast, cooked
    "maiale alla griglia": 28101,         # Pork, chop, grilled/pan-fried
    "carne di maiale bollita": 28205,     # Pork, meat, cooked (average)
    "salsiccia di maiale": 30051,         # Sausage meat, pure pork, raw
    "pancetta": 28858,                    # Pancetta (curata)
    "pancetta tesa": 28858,               # Pancetta
    "pancetta cruda": 28002,              # Pork, belly, raw
    "pancetta affumicata": 28858,         # Pancetta (pancia grassa curata; 28727 era bacon back magro, sbagliato per l'IT)
    "pancetta bollita": 28205,            # Pork, meat, cooked (average)
    "pancetta fritta": 28101,             # Pork, chop, grilled/pan-fried
    "guanciale": 28858,                   # ~Pancetta: nessun guanciale CIQUAL, pari famiglia curata-grassa
    "guanciale amatriciano": 28858,       # idem
    "guanciale fritto": 28858,            # ~Pancetta grassa curata (28727 bacon back era troppo magro)
    "salame milano": 30301,               # Dry sausage, pure pork
    "frankfurter": 30134,                 # Frankfurter sausage
    "salsiccia affumicata": 30102,        # Smoked sausage, raw
    "salsiccia affumicata estiva": 30300, # Dry sausage (summer sausage ~ semi-secca)
    "fegato di maiale": 40113,            # Liver, pork, cooked
    #   formaggi
    "formaggio": 12999,                   # Cheese (average)
    "formaggio di capra": 12807,          # Cheese, from goat's milk, from raw milk
    "formaggio cheddar": 12726,           # Cheddar cheese, cow
    "formaggio erborinato": 12520,        # Blue cheese, cow
    "fiocchi di latte": 19646,            # Quark, plain, 2-3% fat (~cottage: nessun cottage CIQUAL)
    "formaggio spalmabile": 12068,        # Uncured soft cheese, spreadable, plain
    "formaggio cremoso": 12068,           # idem (cream cheese)
    "formaggio russo": 12755,             # Saint-Paulin semi-hard cow (Rossiysky ~ semidura)
    "formaggio di munster": 12039,        # Munster cheese, cow
    "formaggio di pecora": 12122,         # Pecorino cheese, ewe
    "pecorino di pienza": 12122,          # Pecorino cheese, ewe
    "latteria turnaria": 12755,           # Saint-Paulin semi-hard cow (Latteria ~ semidura)
    "formaggio domyati": 12061,           # Feta 100% ewe (~brined white: approssimazione)
    "formaggio di limburgo": 12039,       # Munster (washed-rind soft cow)
    "formaggio tilsit": 12755,            # Saint-Paulin semi-hard cow (washed rind)
    "burrata": 12072,                     # Burrata, cow
    "formaggio stagionato / erborinato": 12100,  # Hard cheese (average), stagionato
    #   legumi (attenzione secco vs cotto)
    "soia": 20901,                        # Soybean, seed, whole
    "fagiolo": 20502,                     # Haricot bean, boiled/cooked in water
    "fagiolo rosso": 20503,               # Red kidney bean, boiled/cooked
    "fagiolo rosso secco": 20525,         # Red kidney bean, dried
    "fagioli rossi": 20503,               # Red kidney bean, boiled/cooked (rajma)
    "fagiolo lima": 20318,                # Butter/lima bean, boiled
    "fagiolo nero": 20502,                # ~Haricot boiled (nessun black bean CIQUAL)
    "fagiolo mung": 20531,                # Mung bean, fresh, boiled/cooked
    "fagiolo borlotto": 20293,            # Coco bean, boiled/cooked (borlotto ~ coco)
    "fagiolo cannellino": 20502,          # Haricot bean, boiled (cannellino ~ haricot bianco)
    "fagiolo navy": 20502,                # Haricot bean, boiled (navy ~ haricot bianco)
    "fagiolo pinto": 20502,               # Haricot bean, boiled (pinto ~ fagiolo cotto)
    "fagiolini": 20061,                   # French bean, raw
    "fagiolino": 20061,                   # French bean, raw
    "pisello": 20072,                     # Garden peas, raw
    "pisello crudo": 20072,               # Garden peas, raw
    #   frutta — uva
    "uva concord": 13045,                 # Grape, red, raw
    "uva muscat": 13621,                  # Grape, red, Muscat, raw
    "uva cabernet sauvignon": 13045,      # Grape, red, raw
    "uva fragola": 13045,                 # Grape, red, raw (isabella/fragola)
    "uva sauvignon blanc": 13044,         # Grape, white, raw
    "uva muscadina": 13045,               # Grape, red, raw
    "uva sauvignon": 13044,               # Grape, white, raw
    #   frutta — agrumi
    "arancia sanguinella": 13034,         # Orange, flesh, raw (nessuna arancia rossa specifica)
    "arancia israeliana": 13034,          # Orange, flesh, raw
    "arancia della california": 13034,    # Orange, flesh, raw
    "satsuma": 13024,                     # Clementine/Mandarin orange, raw
    #   frutta — mela/pera/cotogna/melone
    "mela verde": 13121,                  # Apple, Granny Smith, flesh without skin, raw
    "mela cotta": 13175,                  # Apple, flesh without skin, roasted/baked
    "pera bartlett": 13189,               # Pear, var. Williams (Bartlett = Williams)
    "mela cotogna cinese": 13010,         # Quince, raw (approssimazione)
    "mela cotogna giapponese": 13010,     # Quince, raw (approssimazione)
    "cantaloupe": 13026,                  # Melon, cantaloupe, raw
    "muskmelon": 13026,                   # Melon, cantaloupe, raw
    #   frutta — bacche e altro
    "ribes rosso": 13019,                 # Red currant, raw
    "lampone nero": 13015,                # Raspberry, raw
    "fragola di bosco": 13014,            # Strawberry, raw
    "mirtillo palustre": 13028,           # Blueberry, raw
    "mirtillo rabbiteye": 13028,          # Blueberry, raw
    "bilberry": 13028,                    # Blueberry, raw
    "bacche selvatiche": 13997,           # Red berries mix, raw
    "fico secco": 13013,                  # Fig, dried
    # "fico d'india" RIMOSSO: CIQUAL 13063 dà zuccheri 1.02g (voce polpa+semi+buccia, diluita) ->
    #   dolce 0.6, falso-basso per un frutto dolce (~9-14g reali). Meglio un buco che un dato falso.
    "oliva": 13184,                       # Olive (average)
    "loquat": 13564,                      # Loquat, raw (nespola)
    "frutto della passione giallo": 13016,# Passion fruit, raw
    "amara": 13110,                       # Morello cherry, raw (amarena/sour cherry)
    # --- ONDATA 11 (cluster alto-uso, 08/12) — caffè->18004 (brewed), tè->18020/18154/18155,
    #     pomodori->20345, tagli di manzo->6001. alim_code CIQUAL 2025 verificato. Esclusi i
    #     concentrati/essiccati senza match pulito (pomodoro secco) e il maiale (ondata a parte).
    "brisket (petto)": 6001,
    "cappello del prete": 6001,
    "carne cruda di manzo": 6001,
    "carne di manzo fritta": 6001,
    "controfiletto di manzo": 6001,
    "costata di manzo": 6001,
    "filetto di manzo": 6001,
    "fiorentina": 6001,
    "guancia di manzo": 6001,
    "manzo (costata)": 6001,
    "manzo alla griglia": 6001,
    "manzo arrosto": 6001,
    "manzo bollito": 6001,
    "ossobuco": 6001,
    "picanha (codone)": 6001,
    "reale di manzo": 6001,
    "scamone di manzo": 6001,
    "tomahawk": 6001,
    "caffè arabica": 18004,
    "caffè bolivia": 18004,
    "caffè brasile (single origin)": 18004,
    "caffè colombia huila": 18004,
    "caffè colombia nariño": 18004,
    "caffè etiopia guji (natural)": 18004,
    "caffè etiopia sidamo": 18004,
    "caffè etiopia yirgacheffe (washed)": 18004,
    "caffè guatemala antigua": 18004,
    "caffè guatemala huehuetenango": 18004,
    "caffè hawaii kona": 18004,
    "caffè kenya nyeri": 18004,
    "caffè lavato": 18004,
    "caffè nicaragua shg": 18004,
    "caffè panama geisha (natural)": 18004,
    "caffè panama geisha (washed)": 18004,
    "caffè peru organic": 18004,
    "caffè pulped natural": 18004,
    "caffè robusta": 18004,
    "caffè solubile freeze-dried": 18004,
    "caffè solubile premium": 18004,
    "caffè sulawesi toraja": 18004,
    "caffè timor-leste": 18004,
    "caffè wet-hulled": 18004,
    "caffè yemen mocha": 18004,
    "pasta di caffè": 18004,
    "tè": 18020,
    "tè delle seychelles": 18020,
    "tè di cola": 18020,
    "tè in bustina": 18020,
    "tè rooibos": 18020,
    "cold brew tè nero": 18154,
    "tè di ceylon": 18154,
    "tè fermentato": 18154,
    "tè nero fermentato russo": 18154,
    "tè nero secco": 18154,
    "tè al gelsomino": 18155,
    "tè matcha shaken": 18155,
    "tè oolong": 18155,
    "tè verde secco": 18155,
    "tè verde sencha": 18155,
    "tè verde tostato": 18155,
    "passata di pomodoro": 20345,
    "pomodoro ciliegino": 20345,
    "pomodoro corbarino": 20345,
    "pomodoro costoluto fiorentino": 20345,
    "pomodoro cuore di bue": 20345,
    "pomodoro datterino": 20345,
    "pomodoro del piennolo del vesuvio dop": 20345,
    "pomodoro marinda (camone)": 20345,
    "pomodoro pelato (conserva)": 20345,
    "pomodoro pizzutello": 20345,
    "pomodoro san marzano": 20345,
    "pomodoro san marzano dop": 20345,
    # --- ONDATA 10 (pasticceria/gelateria/latticini, 08/12) — alto uso da /admin/ampiezza-candidati,
    #     alim_code CIQUAL 2025 verificato sul nome_eng. Niente forzature (vaniglia, sciroppi
    #     aromatizzati, latte evaporato, granella di cacao, cream cheese: nessun match pulito -> esclusi).
    # cacao / cioccolato
    "cacao cerimoniale": 18100, "cacao in polvere 10-12%": 18100, "cacao in polvere 20-22%": 18100,
    "cacao nero": 18100, "cacao tostato": 18100, "burro di cacao": 16030, "cioccolato": 31085,
    # latticini
    "latte intero fresco": 19016, "latte in polvere intero": 19021, "latte parzialmente scremato": 19033,
    "latte di soia": 18900, "panna fresca per latte art": 19411, "panna fresca": 19411,
    "yogurt intero": 19593, "kefir di latte": 19865, "mozzarella di giornata": 19590,
    "parmigiano reggiano 24 mesi": 12120,
    # farine / frutta secca
    "farina 00": 9435, "farina di riso": 9520, "farina di nocciole": 15004,
    "pasta di nocciola 100% piemonte": 15004, "pasta di nocciola (gelato)": 15004,
    "mandorle": 15000, "nocciola tostata": 15033,
    # zucchero / miele
    "zucchero semolato": 31016, "sciroppo di miele": 31008,
    # --- long-tail curato (ondata 9, 02/12) — CIQUAL verificato a occhio ---
    "crusca di grano": 9621,
    "coppa": 28850,
    "amido di riso": 96781,
    "succo di frutto della passione": 2024,
    "tofu affumicato": 20912,
    "succo d'uva": 2016,
    "latte di cocco barista": 18041,
    "farina di farro monococco": 9480,
    "cicoria tostata": 20316,
    "vermicelli di riso": 9900,
    "riso basmati invecchiato": 9119,
    "succo di frutto della passione viola": 2024,
    "succo di frutto della passione ibrido": 2024,
    "succo di frutto della passione giallo": 2024,
    "pasta udon fresca": 9810,
    "whisky di segale": 1005,
    "uvetta di Corinto": 13046,
    "succo di pompelmo fresco": 2025,
    "succo di melograno fresco": 2017,
    "succo di arancia fresco": 2013,
    "succo d'uva moscato": 2016,
    "rum scuro": 1004,
    "rum bianco": 1004,
    "rum agricolo": 1004,
    "passion fruit wine": 5100,
    "noce moscata di calabash": 11048,
    "miso rosso": 20916,
    "miso di riso": 20916,
    "miso di pesce": 20916,
    "miso di noci": 20916,
    "miso di lenticchie": 20916,
    "miso di ceci": 20916,
    "miso d'orzo": 20916,
    "gin contemporaneo": 1002,
    "fruttosio cristallino": 31077,
    "fave essiccate": 20518,
    "farina di soia attiva": 20915,
    "farina di segale integrale": 9532,
    "farina 2": 9415,
    "farina 1": 9410,
    "farina 00 di grano tenero": 9435,
    "aceto di pompelmo": 11018,
    "aceto di melograno": 11018,
    "aceto di fico": 11018,
    # agrumi / frutta
    "pomodoro": 20345, "limone": 13009, "succo di limone": 2007, "lime": 13067,
    "arancia": 13034, "mela": 13039, "fragola": 13014, "lampone": 13015,
    "mirtillo": 13028, "pesca": 13043, "albicocca": 13000, "ciliegia": 13008,
    "mango": 13025, "banana": 13005, "uva": 13045,
    # latticini / uova
    "latte": 19010, "panna": 19411, "burro": 16400, "mozzarella": 19590,
    "parmigiano": 12120, "cheddar": 12726, "uovo": 22000,
    # cereali / amidi
    "farina": 9435, "riso": 9100,
    # carni / pesce
    "manzo": 6001, "pollo": 36003, "petto di pollo": 36003, "salmone": 26223,
    "maiale": 28100, "tonno": 26053,
    # ortaggi / aromi
    "aglio": 11000, "cipolla": 20034, "carota": 20009, "cetriolo": 20019,
    "zucchine": 20020, "peperone": 20087, "spinaci": 20059, "patata": 4023,
    "basilico": 11033, "coriandolo": 11026, "champignon": 20056,
    # grassi / dolci / fondi
    "olio di oliva": 17270, "olio d'oliva": 17270, "zucchero": 31016, "miele": 31008,
    "cacao": 18100, "aceto balsamico": 11091,
    # frutta secca / spezie
    "mandorla": 15000, "nocciola": 15004, "noce": 15005,
    "zenzero": 11074, "cannella": 11025, "pepe nero": 11015,
    # ONDATA 2 — erbe/spezie (forma base, verificata a mano sul nome CIQUAL)
    "rosmarino": 11068, "timo": 11070, "salvia": 11069, "menta": 11027,
    "prezzemolo": 11014, "origano": 11035, "alloro": 11053, "noce moscata": 11048,
    "vaniglia": 11057, "curcuma": 11089, "paprika": 11049, "peperoncino": 20151,
    # latticini
    "ricotta": 19585, "mascarpone": 19584, "gorgonzola": 12524, "pecorino": 12122, "feta": 12060,
    # frutta
    "pera": 13037, "kiwi": 13021, "ananas": 13002, "fico": 13012, "dattero": 13011,
    "uvetta": 13046, "pompelmo": 13040, "cocco": 15006, "melone": 13430, "anguria": 13036, "prugna": 13583,
    # frutta secca / semi
    "pinoli": 15025, "sesamo": 15010, "arachidi": 15001, "anacardi": 15054,
    # cereali / farine
    "avena": 9310, "farro": 9001, "segale": 9390, "grano saraceno": 9380, "mais": 9614,
    # ortaggi / legumi
    "zucca": 20044, "sedano": 20023, "porro": 20039, "broccolo": 20057,
    "cavolfiore": 20016, "ceci": 20516, "lenticchie": 20359,
    # dolcificanti
    "sciroppo d'acero": 31034,
    # ONDATA 3 — frutta/ortaggi curati a mano (alim_code verificato sul nome_eng del CSV
    # CIQUAL; molti portano l'ACIDO, l'asse che USDA non copre).
    "melograno": 13018, "ribes": 13019, "ribes nero": 13007, "mora": 13029,
    "cachi": 13066, "mandarino": 13024, "clementina": 13024, "mela cotogna": 13010,
    "mirtillo rosso": 13113, "uva spina": 13020, "rabarbaro": 13047, "sambuco": 13126,
    "nespola": 13564, "kumquat": 13549, "guava": 13083, "papaya": 13035,
    "maracuja": 13016, "tamarindo": 13080,
    "finocchio": 20028, "carciofo": 20052, "asparago": 20279, "cavolo": 20069,
    "cavoletti di bruxelles": 20058, "bietola": 20004, "rapa": 20064, "barbabietola": 20091,
    "radicchio": 20026, "rucola": 20217, "ravanello": 20045, "lattuga": 20031,
    "fava": 20517, "piselli": 20072, "castagna": 15024, "patata dolce": 4101,
    "melanzana": 20053, "scalogno": 20097, "indivia": 20012, "zucchina": 20020,
    "sedano rapa": 20055, "pastinaca": 20181, "crescione": 20022, "topinambur": 20196,
    "scarola": 20090, "cardo": 20054, "cavolo nero": 20346,
    # ONDATA 4 — pesce/carne/formaggi/cereali/legumi (alim_code verificato sul nome_eng
    # CSV; pesce e carne hanno acido 0 — giusto — ma portano dolce/salato/grasso reali).
    "tacchino": 36311, "coniglio": 34001, "vitello": 6513, "agnello": 21502,
    "merluzzo": 26043, "sogliola": 26135, "sgombro": 26051, "acciuga": 26079,
    "sardina": 26065, "gambero": 10021, "cozza": 10014, "vongola": 10017,
    "ostrica": 10011, "polpo": 10018, "seppia": 10016, "calamaro": 10001,
    "granchio": 10039, "capesante": 10045,  # "aragosta" -> 10015 (Spiny lobster) più sotto; 10010 era astice, rimosso
    "emmental": 12115, "gruviera": 12114, "provola": 12716, "noce pecan": 15026,
    "orzo": 9320, "quinoa": 9340, "miglio": 9330, "bulgur": 9690,
    "fagioli": 20503, "lupini": 20534,
    # coda F&B (9 nov): stragglers rilevanti per bar/forno, codici CIQUAL raw/plain verificati a mano
    "pesca noce": 13399, "frutto della passione": 13016, "kombucha": 18025, "sidro": 5021,
    # ONDATA 5 (11 nov): comuni non ancora mappati, codice CIQUAL raw/plain verificato sul nome_eng.
    # Priorita' agli ingredienti che portano l'ACIDO (acidi_organici in CIQUAL). Scartati per
    # match sporco (solo forme cotte/piatti compositi): soia, senape, crauti, fagiolini, latticello.
    "avocado": 13004,          # Avocado, flesh without skin, pitted, raw (acidi 1.02)
    "yogurt": 19600,           # Yoghurt or fermented milk, plain (average) (acidi 0.95)
    "cicoria": 20026,          # Chicory, raw
    "nettarina": 13399,        # Nectarine, flesh and skin, pitted, raw (average)
    "susina": 13100,           # Plum, flesh and skin, pitted, raw (acidi 1.27)
    "funghi": 20010,           # Mushroom, all types, raw
    "cavolo cappuccio": 20116, # White cabbage, raw (acidi 0.18)
    "tartufo": 20106,          # Black truffle, raw
    "capperi": 11040,          # Capers, pickled in vinegar
    "olive verdi": 13033,      # Olive, green, in brine (acidi 0.31)
    "olive nere": 13032,       # Olive, black, in brine
    # ONDATA 6 (11 nov): dal roster reale (composti_matter.json), codici CIQUAL raw/plain/dried
    # verificati sul nome_eng. Scartati senza match pulito: aceto di vino/riso, bergamotto,
    # cedro, farina di mais/ceci, cime di rapa, anice, concentrato di pomodoro, branzino d'allevamento.
    "aceto": 11018,            # Vinegar (acidi 5.9 — forte)
    "arancia amara": 13432,    # Bitter orange, flesh without skin, raw
    "amarena": 13110,          # Morello cherry, raw
    "acerola": 13055,          # Acerola, flesh and skin, pitted, raw
    "feijoa": 13061,           # Feijoa, flesh without skin, raw
    "fichi secchi": 13013,     # Fig, dried (acidi 0.8)
    "branzino": 26072,         # European bass, raw
    "camembert": 12006,        # Camembert cheese (acidi 0.98)
    "comté": 12110,            # Comté cheese
    "farina di castagne": 9570,# Chestnut flour
    "farina di segale": 9530,  # Rye flour, type 170
    "aneto": 11093,            # Dill, fresh
    "dragoncello": 11092,      # Tarragon, fresh
    "erba cipollina": 11003,   # Chive, fresh
    "cardamomo": 11075,        # Cardamom, powder
    "cumino": 11042,           # Cumin, seed
    "carvi": 11064,            # Caraway, seed
    "chiodi di garofano": 11052, # Cloves
    "fieno greco": 11077,      # Fenugreek, seed
    # ONDATA 7 (11 nov): dal roster, codici CIQUAL raw/plain/no-salt verificati sul nome_eng.
    # NON mappati di proposito (meglio il banco di Michele o CIQUAL non li ha puliti):
    # specialita' DOP/varieta' (pomodori San Marzano/piennolo/datterino, prosciutti DOP,
    # olive taggiasche), tagli di manzo specifici (fiorentina, picanha, ossobuco),
    # botanici/agrumi esotici (bergamotto, yuzu, cedro, chinotto) assenti da CIQUAL.
    "cognac": 1023,            # Brandy, Armagnac or Cognac type
    "whisky": 1005,            # Whisky
    "porcino": 20160,          # Cep or boletus mushroom, raw
    "finferli": 20103,         # Chanterelle or girolle mushroom, raw
    "cardoncelli": 20114,      # Oyster mushroom, raw
    "provolone": 12716,        # Provolone cheese
    "farina di grano duro": 9610, # Durum wheat semolina, raw
    "semola rimacinata": 9610, # Durum wheat semolina, raw (rimacinata)
    "sorgo": 9360,             # Sorghum, wholegrain, raw
    "germe di grano": 9660,    # Wheat germ
    "pistacchio": 15044,       # Pistachio nut, grilled, no added salt
    "anacardo": 15054,         # Cashew nut, grilled, no added salt
    "noci": 15005,             # Walnut, kernel, dried
    # --- NUCLEO: cibi veri usati nei protocolli, codici CIQUAL verificati a mano
    #     dal CSV (non match fuzzy). Chiudono parte dei 120 "da misurare". 2026-11-16.
    "riso arborio": 9100, "riso carnaroli": 9100, "riso per sushi": 9100,  # Rice, white, raw
    "riso basmati": 9119,                 # Rice, basmati, raw
    "farina 0": 9436,                     # Wheat flour, type 55 (for bread)
    "saccarosio": 31016, "destrosio": 31016,   # Sugar, white (dolce ~ puro)
    "cacao amaro in polvere": 18100,      # Cocoa powder, no added sugars
    "cioccolato amaro": 31005,            # Dark chocolate, 50% cocoa
    "miele millefiori": 31008,            # Honey
    "arachide": 15001,                    # Peanut, no added salt
    "uvetta sultanina": 13046,            # Raisin
    "zenzero fresco": 11074,              # Ginger, raw
    "gelatina in fogli": 11007,           # Gelatin, dried
    "amido di mais": 9510,                # Maize/corn starch
    "fecola di patate": 4090,             # Potato starch
    "latte di cocco": 18041,              # Coconut milk
    "semi di lino": 15034,                # Flaxseed, seed
    "succo di lime fresco": 2030,         # Lime juice, fresh
    "succo di limone fresco": 2007,       # Lemon juice, homemade
    "pangrattato": 7500,                  # Breadcrumbs
    "tuorlo": 22002,                      # Egg yolk, raw
    "concentrato di pomodoro": 20068,     # Tomato paste, concentrated
    "cardamomo verde": 11075,             # Cardamom, powder
    "coriandolo fresco": 11094,           # Coriander, fresh
    "cipollotto": 11003,                  # Chive or spring onion, fresh
    "olive taggiasche": 13131,            # Olive, black, in oil
    "pecorino romano": 12122,             # Pecorino cheese, ewe's milk
    "ricotta di pecora": 19585,           # Ricotta (cow) ~ approssimazione di classe
    "prosciutto": 28812,                  # Dry-cured ham
    "orata": 26080,                       # Gilthead seabream, wild, raw
    "fave secche": 20518,                 # Broad bean, dried
    "fagioli borlotti": 20501,            # Haricot bean, dried (~ borlotti)
    "aceto di vino bianco": 11018, "aceto di mele": 11018, "aceto di riso": 11018,  # Vinegar
    # --- NUCLEO lotto 2: altri cibi misurabili (codici CIQUAL verificati). 2026-11-16.
    "latte magro in polvere": 19054, "latte in polvere scremato": 19054,  # Milk powder, skimmed
    "bacca di vaniglia": 11057,            # Vanilla, pod
    "confettura": 31024,                   # Jam, strawberry (rappresentativo generico)
    "arancia candita": 31021,              # Candied orange peel
    "cedro candito": 31027,                # Candied fruit
    "panna fresca 35%": 19411,             # Cream (= mappatura 'panna' esistente)
    # ONDATA 3 — cibi veri scoperti (copertura-gusti, 19/11). Codici CIQUAL
    # verificati a mano su data/ciqual2025_norm.csv (record "raw" dove esiste).
    "acciughe": 26177,            # Anchovy, salted, in oil — "acciughe" = prodotto conservato (uso IT). Era 26079 (fresco, salato 1.3 sbagliato). Match confidente -> si applica con &rimappa_stato=1 (vedi _RIMAPPA_STATO). "Alici di menaica" resta il fresco.
    "astice": 10010,              # Lobster, raw
    "aragosta": 10015,            # Spiny lobster, raw
    "asparagi verdi": 20279,      # Asparagus, green, raw
    "asparagi crudi": 20279,      # Asparagus, green, raw
    "asparagi bianchi": 20282,    # Asparagus, white or purple, peeled, raw
    "merluzzo": 26043,            # Cod, raw
    "baccalà": 26024,             # Cod, salted (merluzzo salato: salato alto corretto)
    "amarena": 13110,             # Morello cherry, raw
    "melograno": 13018,           # Pomegranate, flesh, raw
    "fico": 13012,                # Fig, raw
    # ONDATA 4 — fix errori trovati nell'audit profili (19/11). Item salati/curati
    # con salato sbagliato o mancante, e aceto senza acido. Codici verificati su CSV.
    "acciuga salata": 26177,      # Anchovy, salted, in oil (sodio 3600 -> salato alto)
    "acciughe sott'olio": 26177,  # idem (prodotto salato)
    "bresaola": 28860,            # Viande des Grisons / dried beef (sodio 1530)
    "speck": 28801,               # Cured ham, smoked (sodio 2050)
    "aceto di vino": 11018,       # Vinegar (acidi 5.9 -> acido alto)
    # ONDATA 5 — altri fuzzy-USDA sbagliati trovati nell'audit allargato (131 regole).
    # Prodotti compositi con record CIQUAL puro verificato; recupero via supera_usda.
    "cioccolato al latte": 31004, # Milk chocolate, bar (zuc 56 -> dolce; gra 31)
    "maionese": 11054,            # Mayonnaise 70% fat (gra 74.5 -> grasso alto)
    "salmone affumicato": 26037,  # Salmon, smoked (sodio 1220 -> salato alto)
    "senape": 11013,              # Mustard (sodio 2300 -> salato)
    # ONDATA 6 — errori fuzzy-USDA dal campione live 20/11 (match ricerca su record sbagliato).
    # Recupero via supera_usda=1 (tutti e tre hanno fonte "USDA ... (match ricerca)").
    # Codici verificati sul CSV CIQUAL. Vedi claude/MATTER-PIANO-POPOLAMENTO-DATI.md.
    "sale": 11017,                # Salt, white, no fortification (sodio 39100 -> salato 10, grasso 0: oggi 5.3/10 assurdo)
    "prosciutto crudo": 28812,    # Dry-cured ham (sodio 2250 -> salato ~7.4: oggi 0.9, agganciato al maiale fresco)
    "caffè": 18071,               # Espresso coffee, ready-to-drink (zuccheri 0 -> dolce 0: oggi dolce 4.3 artefatto)
    # ONDATA 7 — decisioni di Michele (20/11):
    "cioccolato fondente": 31074, # Dark chocolate 70% cocoa (zuc 17.9 -> dolce ~5.6; grasso 46.3 -> ~8.9). Fuzzy-USDA -> supera_usda=1.
    # "acciughe" -> #26177 (salato), rimappato sopra: match confidente, si applica con &rimappa_stato=1.
    # NON aggiunti di proposito:
    # - "colatura di alici" / "pasta di acciughe": CIQUAL non le ha -> restano vuote o misura al banco.
    # - "olio di girasole" (CIQUAL non ha l'olio di semi puro) e "lardo" (ambiguo) -> niente aggancio incerto.

    # ONDATA 8 (ampiezza, 01/12) — candidati ad alto uso da /admin/ampiezza-candidati,
    # alim_code verificato sul nome_eng del CSV CIQUAL, forma base corretta (mai crudo->cotto).
    "tè nero": 18154,                   # Black tea, brewed, no added sugars
    "tè verde": 18155,                  # Green tea, brewed, no added sugars
    "birra": 5001,                      # Beer, regular (4-5° alcohol)
    "vino bianco": 5215,                # Wine, white, dry
    "vino rosso": 5214,                 # Wine, red
    "gruyère": 12114,                   # Gruyere cheese, from cow's milk
    "parmigiano reggiano": 12120,       # Parmesan cheese (stessa forma di "parmigiano")
    "formaggio comté": 12110,           # Comté cheese, from cow's milk
    "formaggio svizzero": 12115,        # Emmental cheese (tipo svizzero)
    "cioccolato fondente 70%": 31074,   # Dark chocolate 70% cocoa (come "cioccolato fondente")
    "riso integrale": 9102,             # Rice, wholegrain, raw
    "shiitake essiccato": 20211,        # Shiitake mushroom, dried (forma essiccata, non fresco)
    # NON in questa ondata (richiedono scelta/forma): "olio"/"vino"/"tè" generici (ambigui);
    # tagli di manzo e forme cotte/stagionate (manzo arrosto, pancetta, maiale stagionato);
    # "soia" (CIQUAL non ha il fagiolo di soia puro); aromi e sciroppi.

    # ONDATA 9 (ampiezza, 01/12) — secondo lotto, alim_code verificato sul nome_eng, forma base.
    "burro di arachidi": 15202,         # Peanut butter or peanut paste
    "arachide cruda": 15001,            # Peanut, no added salt (naturale)
    "arachide tostata": 15053,          # Peanut, grilled, no added salt (tostata)
    "pane": 7001,                       # Bread, French bread, baguette (pane comune)
    "pasta": 9810,                      # Pasta, dry, regular, raw (forma secca base)
    "latte intero": 19016,              # Milk, whole (average) — latte intero di consumo
    # NON in questa ondata: fiocchi di latte/cream cheese (CIQUAL ha solo petit-suisse, forma
    # diversa), salsa di soia (assente), fagioli (scelta secco vs cotto da decidere),
    # varietà di pomodoro DOP (stesso record generico -> evitato per non gonfiare copertura).
}

_ASSI = ("dolce", "salato", "grasso", "acido")

# RIMAPPA_STATO: nodi il cui record va CAMBIATO di forma (es. "acciughe" dal pesce
# fresco #26079 al prodotto conservato/salato #26177, già aggiornato in _MATCH).
# È un match confidente (non fuzzy), quindi supera_usda non lo tocca: si applica solo
# con &rimappa_stato=1, taggato 'corretto' con la motivazione. Documentabile.
_RIMAPPA_STATO = {"acciughe", "pancetta affumicata", "guanciale fritto"}
# pancetta affumicata/guanciale fritto: il reclamo supera_usda era girato col vecchio codice
# 28727 (bacon back magro) scrivendo grasso 1.7. Ora puntano a 28858 (Pancetta grassa);
# rimappa_stato=1 li riderivata corretti (grasso ~7, salato ~7), taggati 'corretto'.


def _deriva(row):
    """Da misure CIQUAL -> fino a 4 assi + grezzo. Solo gli assi con misura presente."""
    out = {}
    if row.get("zuccheri") is not None:
        out["dolce"] = {"val": _interp(row["zuccheri"], _DOLCE), "grezzo": round(row["zuccheri"], 2)}
    if row.get("sodio") is not None:
        out["salato"] = {"val": _interp(row["sodio"], _SALATO), "grezzo": round(row["sodio"], 1)}
    if row.get("grasso") is not None:
        out["grasso"] = {"val": _interp(row["grasso"], _GRASSO), "grezzo": round(row["grasso"], 2)}
    if row.get("acidi") is not None:
        out["acido"] = {"val": _interp(row["acidi"], _ACIDO), "grezzo": round(row["acidi"], 2),
                        "nota": "da acidi organici, non pH"}
    return out


# Pannello nutrizionale standard (etichetta EU 1169/2011) dai campi CIQUAL presenti.
# Gli 8 campi dell'etichetta sono tutti coperti: i 4 assi/compositivi vengono dal CSV
# storico (grasso/zuccheri/sodio), i 5 extra (energia/proteine/carboidrati/fibre/grassi
# saturi) dal file CIQUAL completo in join (vedi _tabella). ONESTÀ invariata: un campo
# entra SOLO se CIQUAL ha un valore reale per quell'alimento; dove manca ("-"/traces/<LOQ)
# non si scrive nulla (niente zero inventato, nessuna conversione). Le chiavi coincidono
# con PANNELLO_ETICHETTE del lettore (routes/nutrizionale.py). Mappatura
# chiave_pannello -> (chiave riga interna, unità).
_PANNELLO = [
    ("energia_kcal",  "energia",       "kcal/100g"),  # CIQUAL: Energy, Reg. EU 1169/2011
    ("grassi",        "grasso",        "g/100g"),      # CIQUAL: Fat / grasso_g
    ("grassi_saturi", "grassi_saturi", "g/100g"),      # CIQUAL: FA saturated
    ("carboidrati",   "carboidrati",   "g/100g"),      # CIQUAL: Carbohydrate
    ("zuccheri",      "zuccheri",      "g/100g"),      # CIQUAL: Sugars / zuccheri_g
    ("fibre",         "fibre",         "g/100g"),      # CIQUAL: Fibres
    ("proteine",      "proteine",      "g/100g"),      # CIQUAL: Protein
    ("sodio",         "sodio",         "mg/100g"),     # CIQUAL: Sodium / sodio_mg
]


def _pannello_nutrienti(row):
    """Funzione PURA: da una riga CIQUAL (gusti + join nutrienti completo) estrae il
    pannello nutrizionale dell'etichetta EU 1169/2011, includendo SOLO i campi con un
    valore realmente presente (non None). Dove CIQUAL non ha il dato, il campo non
    viene scritto (niente zero inventato). Forma d'uscita: {chiave: {"valore": x, "unita": u}}."""
    out = {}
    for chiave, kriga, unita in _PANNELLO:
        v = (row or {}).get(kriga)
        if v is not None:
            out[chiave] = {"valore": round(float(v), 2), "unita": unita}
    return out


def _nutri_da_scrivere(nutri, nutrienti_vecchio, nutr_meta_vecchio):
    """Decide (PURO) se persistere il pannello CIQUAL `nutri`. Regole:
    - niente da scrivere se il nuovo pannello è vuoto;
    - fill-only: mai sopra un blocco con stato diverso da derivato/stimato/assente;
    - NO-DOWNGRADE: se il nodo ha GIÀ un blocco nutrienti, si scrive solo se il
      nuovo pannello ha PIÙ campi di quello esistente. Così un pannello più ricco
      (es. USDA a 8 campi) non viene mai sostituito da uno più povero (CIQUAL a 3).
    La `fonte` resta UNICA per blocco (nessuna provenienza per-campo)."""
    if not nutri:
        return False
    stato = (nutr_meta_vecchio or {}).get("stato")
    if stato not in (None, "derivato", "stimato"):
        return False
    vecchio = nutrienti_vecchio if isinstance(nutrienti_vecchio, dict) else {}
    if vecchio and len(nutri) <= len(vecchio):
        return False  # no-downgrade: non sostituire un pannello uguale o più ricco
    return True


@bp_gusti_ciqual.route("/admin/deriva-gusti-ciqual", methods=["GET", "POST"])
def deriva_gusti_ciqual():
    """DRY-RUN di default (auth: header X-Admin-Secret o sessione admin). Con &esegui=1 scrive (fill-only, backup+transazione).
    &offset / &limite per lavorare a blocchi. Dati locali CIQUAL: niente rete."""
    import psycopg2

    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    dburl = os.environ.get("DATABASE_URL")
    if not dburl:
        return jsonify({"errore": "DATABASE_URL non disponibile"}), 400

    tbl = _tabella()
    if not tbl:
        return jsonify({"errore": "tabella CIQUAL non trovata (data/ciqual2025_norm.csv)"}), 500

    esegui = request.args.get("esegui") == "1"
    # &supera_usda=1: la fonte CIQUAL verificata (ID vero) può RECLAMARE un asse oggi
    # derivato da un "match ricerca" USDA (match fuzzy, a volte sul cibo sbagliato —
    # es. cotogna con grasso/salato da un record non-cotogna). Mai tocca corretto/
    # verificato al banco, né derivati USDA non-fuzzy. Senza il flag: comportamento storico.
    supera_usda = request.args.get("supera_usda") == "1"
    # &correggi_acido=1: sostituisce l'asse ACIDO quando e' un derivato vecchio che diverge
    # (>=0.5) dalla derivazione nuova agganciata all'acidita' grezza CIQUAL. Backup + tag
    # 'corretto'. Mai tocca corretto/verificato/misurato, ne' assi diverse da acido.
    correggi_acido = request.args.get("correggi_acido") == "1"
    # &rimappa_stato=1: per i nodi in _RIMAPPA_STATO (es. "acciughe" -> record salato)
    # forza la riderivazione dal nuovo record di _MATCH e tagga 'corretto'. Serve perché
    # è un match confidente, non fuzzy. Mai tocca verificato/misurato.
    rimappa_stato = request.args.get("rimappa_stato") == "1"
    try:
        limite = int(request.args.get("limite", "0"))
    except ValueError:
        limite = 0
    try:
        offset = int(request.args.get("offset", "0"))
    except ValueError:
        offset = 0
    if offset < 0:
        offset = 0

    coppie = list(_MATCH.items())
    if offset:
        coppie = coppie[offset:]
    if limite > 0:
        coppie = coppie[:limite]

    conn = None
    try:
        conn = psycopg2.connect(dburl)
        conn.autocommit = False
        cur = conn.cursor()
        if esegui:
            cur.execute("""CREATE TABLE IF NOT EXISTS _backup_gusti_derivati
                           (id TEXT, data_old JSONB, ts TIMESTAMPTZ DEFAULT NOW())""")

        campione, scritti, saltati_nomatch, saltati_protetti, saltati_dato = [], 0, 0, 0, 0
        reclamati_da_match_ricerca = 0  # assi strappati a un match fuzzy USDA (solo con supera_usda=1)
        corretti_acido = 0  # acido-derivato gonfiato sostituito dal nuovo (solo con correggi_acido=1)
        rimappati = 0  # assi riderivati da un record di forma diversa (solo con rimappa_stato=1)
        cambi_proposti = []  # elenco leggibile dei soli ingredienti che cambierebbero (anteprima DRY-RUN)
        nutrienti_scrivibili = 0  # quanti pannelli nutrizionali verrebbero riempiti

        for nome_it, code in coppie:
            # 1) nodo italiano (match esatto sul nome, minuscolo)
            cur.execute("""SELECT id, name, data FROM nodes
                           WHERE type IN ('Ingrediente','Prodotto') AND LOWER(name)=LOWER(%s)
                           ORDER BY (id LIKE 'ing-%%') DESC, id LIMIT 1""", (nome_it,))
            row = cur.fetchone()
            if not row:
                saltati_nomatch += 1
                continue
            nid, nome_nodo, data = row
            dd = data if isinstance(data, dict) else (json.loads(data) if data else {})

            # esclusione rari/DOP
            testo = (str(nome_nodo) + " " + str(dd.get("kind", "")) + " " + str(dd.get("varieta_di", ""))).lower()
            if dd.get("kind") == "varieta" or any(x in testo for x in _ESCLUDI):
                saltati_protetti += 1
                continue

            cq = tbl.get(code)
            if not cq:
                saltati_dato += 1
                continue
            der = _deriva(cq)
            if not der:
                saltati_dato += 1
                continue

            prop = dict(dd.get("proprieta", {}) or {})
            meta = dict(dd.get("proprieta_meta", {}) or {})

            riga = {"nodo": nid, "nome": nome_nodo, "fdc_id": code,
                    "nome_usda": cq.get("nome", ""), "assi": {}}
            cambi = {}
            for asse in _ASSI:
                if asse not in der:
                    continue
                vecchio = prop.get(asse)
                meta_asse = meta.get(asse, {}) or {}
                stato_vecchio = meta_asse.get("stato")
                fonte_vecchia = str(meta_asse.get("fonte", ""))
                # un asse derivato da match fuzzy USDA è reclamabile da CIQUAL (ID verificato)
                e_match_fuzzy = "match ricerca" in fonte_vecchia.lower()
                # fill-only: mai su corretto/verificato. Un derivato USDA resta, SALVO
                # (con supera_usda=1) quando è un match fuzzy: lì vince l'ID CIQUAL.
                scrivibile = stato_vecchio in (None, "stimato")
                reclamo = (supera_usda and stato_vecchio == "derivato" and e_match_fuzzy)
                if reclamo:
                    scrivibile = True
                # correzione acido: ciqual-v1 e' agganciata all'acidita' grezza CIQUAL.
                # Dove l'acido e' un derivato vecchio gonfiato (scarto >=0.5 dal nuovo), con
                # correggi_acido=1 lo sostituiamo. Mai su corretto/verificato/misurato.
                e_correzione = False
                if (correggi_acido and asse == "acido" and stato_vecchio == "derivato"
                        and der[asse].get("grezzo") is not None):
                    try:
                        scarto = abs(float(der[asse]["val"]) - float(vecchio)) if vecchio is not None else 999.0
                    except (TypeError, ValueError):
                        scarto = 999.0
                    if scarto >= 0.5:
                        scrivibile = True
                        e_correzione = True
                # rimappa di forma (es. "acciughe" -> record salato): forza la riderivazione
                # dal nuovo record di _MATCH, solo su derivato/stima, mai su verificato/misurato.
                e_rimappa = False
                if (rimappa_stato and nome_it in _RIMAPPA_STATO
                        and stato_vecchio in (None, "stimato", "derivato")):
                    scrivibile = True
                    e_rimappa = True
                riga["assi"][asse] = {
                    "vecchio": vecchio, "stato_vecchio": stato_vecchio or "stimato/non-taggato",
                    "fonte_vecchia": fonte_vecchia or None,
                    "nuovo_derivato": der[asse]["val"], "grezzo": der[asse]["grezzo"],
                    "scrivibile": scrivibile, "reclamato_da_match_ricerca": reclamo,
                    "correzione": e_correzione, "rimappa": e_rimappa,
                }
                if scrivibile:
                    cambi[asse] = (der[asse]["val"], der[asse], e_correzione, e_rimappa)
                    if reclamo:
                        reclamati_da_match_ricerca += 1
                    if e_correzione:
                        corretti_acido += 1
                    if e_rimappa:
                        rimappati += 1

            # pannello nutrizionale completo (solo campi CIQUAL realmente presenti):
            # fill-only + no-downgrade (mai sostituire un pannello esistente più ricco).
            nutri = _pannello_nutrienti(cq)
            nutr_scrivibile = _nutri_da_scrivere(nutri, dd.get("nutrienti"), dd.get("nutrienti_meta", {}))
            riga["nutrienti"] = nutri
            riga["nutrienti_scrivibile"] = nutr_scrivibile
            if nutr_scrivibile:
                nutrienti_scrivibili += 1

            # anteprima leggibile: solo gli ingredienti che cambierebbero davvero
            if cambi or nutr_scrivibile:
                cambi_proposti.append({
                    "nome": nome_it,
                    "gusti": {a: {"vecchio": riga["assi"][a]["vecchio"],
                                  "nuovo": v[0],
                                  "stato_vecchio": riga["assi"][a]["stato_vecchio"],
                                  "motivo": ("acido-corretto" if v[2] else "rimappa-stato" if v[3] else "reclamo-CIQUAL")}
                              for a, v in cambi.items()},
                    "pannello_nutrizionale": bool(nutr_scrivibile),
                })

            if len(campione) < 40:
                campione.append(riga)

            # 2) scrittura (solo con esegui=1)
            if esegui and (cambi or nutr_scrivibile):
                cur.execute("INSERT INTO _backup_gusti_derivati (id, data_old) VALUES (%s, %s)",
                            (nid, json.dumps(dd, ensure_ascii=False)))
                for asse, (nuovo, info, e_corr, e_rim) in cambi.items():
                    prop[asse] = nuovo
                    if e_corr:
                        m = {"stato": "corretto",
                             "fonte": f"{FONTE} #{code} (acidita' titolabile)",
                             "formula": FORMULA_VER, "grezzo": info["grezzo"],
                             "nota": "acido corretto: agganciato all'acidita' grezza CIQUAL "
                                     "(sostituisce un derivato precedente gonfiato)"}
                    elif e_rim:
                        m = {"stato": "corretto", "fonte": f"{FONTE} #{code}",
                             "formula": FORMULA_VER, "grezzo": info["grezzo"],
                             "nota": "forma corretta: «acciughe» = prodotto conservato/salato "
                                     "(sostituisce il record del pesce fresco)"}
                    else:
                        m = {"stato": "derivato", "fonte": f"{FONTE} #{code}",
                             "formula": FORMULA_VER, "grezzo": info["grezzo"]}
                        if asse == "acido":
                            m["nota"] = "da acidi organici, non pH"
                    meta[asse] = m
                dd["proprieta"] = prop
                dd["proprieta_meta"] = meta
                if nutr_scrivibile:
                    dd["nutrienti"] = nutri
                    dd["nutrienti_meta"] = {"stato": "derivato", "fonte": f"{FONTE} #{code}",
                                            "formula": FORMULA_VER}
                cur.execute("UPDATE nodes SET data=%s WHERE id=%s", (json.dumps(dd, ensure_ascii=False), nid))
                scritti += 1

        if esegui:
            conn.commit()
        cur.close()
        conn.close()

        return jsonify({
            "dry_run": (not esegui),
            "fonte": FONTE,
            "formula": FORMULA_VER,
            "match_tentati": len(coppie),
            "offset": offset,
            "totale_match_curati": len(_MATCH),
            "nodi_non_trovati": saltati_nomatch,
            "saltati_protetti_rari": saltati_protetti,
            "saltati_dato": saltati_dato,
            "saltati_usda": 0,  # compat col pannello (CIQUAL è locale, nessun rate-limit)
            "supera_usda": supera_usda,
            "correggi_acido": correggi_acido,
            "rimappa_stato": rimappa_stato,
            "reclamati_da_match_ricerca": reclamati_da_match_ricerca,
            "corretti_acido": corretti_acido,
            "rimappati": rimappati,
            "nutrienti_scrivibili": nutrienti_scrivibili,
            "ingredienti_che_cambiano": len(cambi_proposti),
            "cambi_proposti": cambi_proposti,
            "scritti": scritti if esegui else 0,
            "nota": ("DRY RUN: nessun dato modificato. Aggiungi &esegui=1 per scrivere."
                     if not esegui else
                     "ESEGUITO: fill-only in transazione; backup in _backup_gusti_derivati; "
                     "assi dolce/salato/grasso/acido + pannello nutrienti etichetta EU 1169/2011 "
                     "(energia/grassi/saturi/carboidrati/zuccheri/fibre/proteine/sodio, solo i campi "
                     "con valore reale CIQUAL), mai sovrascritto corretto/verificato. "
                     "Con correggi_acido=1 l'acido-derivato gonfiato viene sostituito e taggato 'corretto'. "
                     "Fonte: Anses. 2025. Ciqual French food composition table."),
            "campione": campione,
        })
    except Exception as e:
        try:
            if conn:
                conn.rollback()
                conn.close()
        except Exception:
            pass
        return jsonify({"errore": _testo_errore(e)}), 500


@bp_gusti_ciqual.route("/admin/audit-nomi-ambigui-ciqual")
def audit_nomi_ambigui_ciqual():
    """READ-ONLY. Per ogni nome nella mappa CIQUAL _MATCH conta i nodi
    Ingrediente/Prodotto che condividono quel nome esatto. I nomi con >1 nodo
    sono ambigui: la mappa 'nome -> codice CIQUAL' applica lo stesso codice a
    specie diverse (es. 4 nodi 'mela cotogna' = cotogna vera + cinese + nana +
    buccia). Mostra gli id e se il meta cita davvero quel codice, così si vede
    dove un codice è stato applicato alla specie sbagliata. Nessuna scrittura."""
    import psycopg2
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    dburl = os.environ.get("DATABASE_URL")
    if not dburl:
        return jsonify({"errore": "DATABASE_URL non disponibile"}), 400
    conn = None
    try:
        conn = psycopg2.connect(dburl)
        cur = conn.cursor()
        ambigui, nodi_totali_ambigui = [], 0
        for nome_it, code in _MATCH.items():
            cur.execute("""SELECT id, data FROM nodes
                           WHERE type IN ('Ingrediente','Prodotto') AND LOWER(name)=LOWER(%s)
                           ORDER BY (id LIKE 'ing-%%') DESC, id""", (nome_it,))
            rows = cur.fetchall()
            if len(rows) <= 1:
                continue
            nodi = []
            for nid, data in rows:
                dd = data if isinstance(data, dict) else (json.loads(data) if data else {})
                meta = dd.get("proprieta_meta", {}) or {}
                # fonti CIQUAL citate adesso sugli assi (per vedere il codice applicato)
                fonti = sorted({str((meta.get(a, {}) or {}).get("fonte", ""))
                                for a in ("dolce", "salato", "grasso", "acido")
                                if (meta.get(a, {}) or {}).get("fonte")})
                nodi.append({"id": nid, "en": ((dd.get("names", {}) or {}).get("en")
                                               or dd.get("nome_en") or ""),
                             "fonti_assi": fonti})
            nodi_totali_ambigui += len(rows)
            ambigui.append({"nome": nome_it, "codice_mappa": code,
                            "n_nodi": len(rows), "nodi": nodi})
        cur.close(); conn.close()
        ambigui.sort(key=lambda x: -x["n_nodi"])
        return jsonify({
            "read_only": True,
            "nomi_mappa_totali": len(_MATCH),
            "nomi_ambigui": len(ambigui),
            "nodi_coinvolti": nodi_totali_ambigui,
            "nota": ("Ogni voce è un nome con più nodi: la mappa CIQUAL applica un solo "
                     "codice a tutte le specie omonime. Dove 'fonti_assi' cita quel codice "
                     "su un nodo che NON è la specie del codice, la provenienza è sbagliata."),
            "dettaglio": ambigui,
        })
    except Exception as e:
        try:
            if conn: conn.close()
        except Exception:
            pass
        return jsonify({"errore": _testo_errore(e)}), 500


@bp_gusti_ciqual.route("/admin/disambigua-nodo", methods=["GET", "POST"])
def disambigua_nodo():
    """Disambigua UN nodo omonimo: rinomina + toglie una fonte-specie prestata.
    DRY-RUN di default. Parametri:
      id      (obbligatorio) id esatto del nodo
      nome    (opz) nuovo nome reale del nodo (es. 'mela cotogna cinese').
      strip   (opz) sottostringa di fonte: ogni asse dolce/salato/grasso/acido la
              cui 'fonte' la contiene torna a stato='stimato' (tolte fonte/grezzo/
              formula) — niente provenienza falsa di un'altra specie. Il VALORE
              numerico resta come stima, senza più spacciare una fonte.
      esegui=1 scrive (transazione + backup in _backup_disambigua).
    Mai cancella il nodo. Reversibile dal backup."""
    import psycopg2
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    dburl = os.environ.get("DATABASE_URL")
    if not dburl:
        return jsonify({"errore": "DATABASE_URL non disponibile"}), 400
    nid = request.args.get("id", "").strip()
    if not nid:
        return jsonify({"errore": "manca id"}), 400
    nuovo_nome = request.args.get("nome", "").strip()
    strip = request.args.get("strip", "").strip()
    # &ripristina_backup=1: ripristina l'ultimo data_old salvato in _backup_gusti_derivati
    # per questo id (annulla un reclamo/scrittura sbagliata). Salva prima lo stato corrente
    # in _backup_disambigua, quindi è reversibile. Usa solo id + questo flag (niente strip/nome).
    ripristina = request.args.get("ripristina_backup") == "1"
    esegui = request.args.get("esegui") == "1"
    conn = None
    try:
        conn = psycopg2.connect(dburl)
        conn.autocommit = False
        cur = conn.cursor()
        cur.execute("SELECT id, name, data FROM nodes WHERE id=%s", (nid,))
        row = cur.fetchone()
        if not row:
            cur.close(); conn.close()
            return jsonify({"errore": "nodo non trovato", "id": nid}), 404
        _id, nome_vecchio, data = row
        dd = data if isinstance(data, dict) else (json.loads(data) if data else {})
        meta = dict(dd.get("proprieta_meta", {}) or {})

        # --- ripristino dal backup (ha priorità sullo strip/rename) ---
        if ripristina:
            cur.execute("""SELECT data_old FROM _backup_gusti_derivati
                           WHERE id=%s ORDER BY ts DESC LIMIT 1""", (nid,))
            brow = cur.fetchone()
            if not brow:
                cur.close(); conn.close()
                return jsonify({"errore": "nessun backup in _backup_gusti_derivati per questo id", "id": nid}), 404
            data_old = brow[0]
            dd_old = data_old if isinstance(data_old, dict) else json.loads(data_old)
            diff = {}
            for a in ("dolce", "salato", "grasso", "acido"):
                vo = (dd_old.get("proprieta", {}) or {}).get(a)
                vn = (dd.get("proprieta", {}) or {}).get(a)
                if vo != vn:
                    diff[a] = {"attuale": vn, "ripristinato": vo}
            azione = {"id": nid, "nome": nome_vecchio, "operazione": "ripristina_backup",
                      "assi_ripristinati": diff, "dry_run": (not esegui)}
            if esegui and diff:
                cur.execute("""CREATE TABLE IF NOT EXISTS _backup_disambigua
                               (id TEXT, name_old TEXT, data_old JSONB, ts TIMESTAMPTZ DEFAULT NOW())""")
                cur.execute("INSERT INTO _backup_disambigua (id, name_old, data_old) VALUES (%s,%s,%s)",
                            (nid, nome_vecchio, json.dumps(dd, ensure_ascii=False)))
                cur.execute("UPDATE nodes SET data=%s WHERE id=%s",
                            (json.dumps(dd_old, ensure_ascii=False), nid))
                conn.commit()
                azione["scritto"] = True
            else:
                azione["scritto"] = False
            azione["nota"] = ("DRY RUN: aggiungi &esegui=1 per ripristinare."
                              if not esegui else
                              "ESEGUITO: nodo riportato all'ultimo data_old; stato precedente in _backup_disambigua.")
            cur.close(); conn.close()
            return jsonify(azione)

        assi_strippati = []
        if strip:
            for a in ("dolce", "salato", "grasso", "acido"):
                m = meta.get(a) or {}
                if strip.lower() in str(m.get("fonte", "")).lower():
                    assi_strippati.append({"asse": a, "fonte_tolta": m.get("fonte"),
                                           "grezzo_tolto": m.get("grezzo")})
                    meta[a] = {"stato": "stimato"}

        azione = {
            "id": nid,
            "nome_vecchio": nome_vecchio,
            "nome_nuovo": (nuovo_nome or nome_vecchio),
            "rinomina": bool(nuovo_nome and nuovo_nome != nome_vecchio),
            "assi_riportati_a_stima": assi_strippati,
            "strip": strip or None,
        }

        if esegui and (azione["rinomina"] or assi_strippati):
            cur.execute("""CREATE TABLE IF NOT EXISTS _backup_disambigua
                           (id TEXT, name_old TEXT, data_old JSONB, ts TIMESTAMPTZ DEFAULT NOW())""")
            cur.execute("INSERT INTO _backup_disambigua (id, name_old, data_old) VALUES (%s,%s,%s)",
                        (nid, nome_vecchio, json.dumps(dd, ensure_ascii=False)))
            if assi_strippati:
                dd["proprieta_meta"] = meta
            if azione["rinomina"]:
                names = dict(dd.get("names", {}) or {})
                if names.get("it"):
                    names["it"] = nuovo_nome
                    dd["names"] = names
                cur.execute("UPDATE nodes SET name=%s, data=%s WHERE id=%s",
                            (nuovo_nome, json.dumps(dd, ensure_ascii=False), nid))
            else:
                cur.execute("UPDATE nodes SET data=%s WHERE id=%s",
                            (json.dumps(dd, ensure_ascii=False), nid))
            conn.commit()
            azione["scritto"] = True
        else:
            azione["scritto"] = False

        cur.close(); conn.close()
        azione["dry_run"] = (not esegui)
        azione["nota"] = ("DRY RUN: aggiungi &esegui=1 per scrivere."
                          if not esegui else
                          "ESEGUITO: backup in _backup_disambigua; nodo mai cancellato.")
        return jsonify(azione)
    except Exception as e:
        try:
            if conn:
                conn.rollback(); conn.close()
        except Exception:
            pass
        return jsonify({"errore": _testo_errore(e)}), 500


@bp_gusti_ciqual.route("/admin/copertura-gusti")
def copertura_gusti():
    """READ-ONLY. Mappa della copertura: per ogni asse di gusto conta quanti nodi
    Ingrediente/Prodotto hanno un valore e quanti NO, e restituisce un campione
    (fino a &limite, default 150) di NOMI scoperti per asse. Serve a curare
    l'estensione del match nome->record (CIQUAL/USDA) su nodi veri, non alla cieca:
    e' la lista-bersaglio del 'Livello A' del piano dati. Nessuna scrittura."""
    import psycopg2
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    dburl = os.environ.get("DATABASE_URL")
    if not dburl:
        return jsonify({"errore": "DATABASE_URL non disponibile"}), 400
    try:
        limite = int(request.args.get("limite", "150"))
    except ValueError:
        limite = 150
    limite = max(1, min(limite, 1000))
    assi = ["acido", "umami", "amaro", "dolce", "salato", "grasso"]
    # "comune" = ingrediente generico da banco: nome in minuscolo e senza underscore.
    # Esclude DOP/IGP e nomi propri (Title Case: "Agnello d'Alpago", "Aceite de Madrid")
    # e botaniche/oli essenziali (underscore: abies_alba, achillea_micrantha_oil).
    # Questi ultimi NON devono avere un gusto base: gonfiano solo il denominatore.
    COMUNE = "name ~ '^[[:lower:]]' AND position('_' in name) = 0"
    conn = None
    try:
        conn = psycopg2.connect(dburl)
        cur = conn.cursor()
        cur.execute("""SELECT COUNT(*) FROM nodes
                       WHERE type IN ('Ingrediente','Prodotto')""")
        totale = cur.fetchone()[0]
        cur.execute("SELECT COUNT(*) FROM nodes WHERE type IN ('Ingrediente','Prodotto') AND " + COMUNE)
        totale_comuni = cur.fetchone()[0]
        out = {}
        for asse in assi:
            # ha valore = proprieta ha la chiave asse e non e' null
            cur.execute("""SELECT COUNT(*) FROM nodes
                           WHERE type IN ('Ingrediente','Prodotto')
                             AND (data->'proprieta'->>%s) IS NOT NULL""", (asse,))
            con = cur.fetchone()[0]
            # copertura VERA: solo sugli ingredienti generici
            cur.execute("SELECT COUNT(*) FROM nodes WHERE type IN ('Ingrediente','Prodotto') AND "
                        + COMUNE + " AND (data->'proprieta'->>%s) IS NOT NULL", (asse,))
            con_comuni = cur.fetchone()[0]
            cur.execute("SELECT name FROM nodes WHERE type IN ('Ingrediente','Prodotto') AND "
                        + COMUNE + " AND (data->'proprieta'->>%s) IS NULL ORDER BY name LIMIT %s",
                        (asse, limite))
            scoperti_comuni = [r[0] for r in cur.fetchall()]
            out[asse] = {
                "con_valore": con, "senza_valore": totale - con,
                "copertura_pct_grezza": round(100.0 * con / totale, 1) if totale else 0,
                "comuni_con_valore": con_comuni,
                "comuni_senza_valore": totale_comuni - con_comuni,
                "copertura_pct_comuni": round(100.0 * con_comuni / totale_comuni, 1) if totale_comuni else 0,
                "esempi_comuni_scoperti": scoperti_comuni,
            }
        cur.close(); conn.close()
        return jsonify({"ok": True, "totale_nodi": totale, "totale_comuni": totale_comuni,
                        "limite_esempi": limite, "assi": out,
                        "nota": "Sola lettura. 'copertura_pct_comuni' e' la copertura VERA "
                                "(solo ingredienti generici); la grezza e' gonfiata da oli "
                                "essenziali, botaniche e DOP che non hanno gusto base. "
                                "'esempi_comuni_scoperti' = la lista-bersaglio reale da curare."})
    except Exception as e:
        try:
            if conn:
                conn.close()
        except Exception:
            pass
        return jsonify({"errore": _testo_errore(e)}), 500


@bp_gusti_ciqual.route("/admin/nodi-doppioni")
def nodi_doppioni():
    """READ-ONLY. Nodi Ingrediente/Prodotto con lo STESSO nome (case-insensitive)
    presenti piu' volte: sono i doppioni (es. 'cioccolato al latte' su 2 nodi,
    'assenzio' su 5). Per ciascuno: quante copie e gli id. E' la lista per la
    deduplica (l'endpoint /admin/disambigua lavora un nodo alla volta). Nessuna
    scrittura."""
    import psycopg2
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    dburl = os.environ.get("DATABASE_URL")
    if not dburl:
        return jsonify({"errore": "DATABASE_URL non disponibile"}), 400
    try:
        limite = int(request.args.get("limite", "200"))
    except ValueError:
        limite = 200
    limite = max(1, min(limite, 2000))
    conn = None
    try:
        conn = psycopg2.connect(dburl)
        cur = conn.cursor()
        cur.execute("""SELECT LOWER(name) AS ln, COUNT(*) AS n,
                              array_agg(id ORDER BY id) AS ids
                       FROM nodes
                       WHERE type IN ('Ingrediente','Prodotto')
                       GROUP BY LOWER(name)
                       HAVING COUNT(*) > 1
                       ORDER BY COUNT(*) DESC, LOWER(name)
                       LIMIT %s""", (limite,))
        righe = cur.fetchall()
        # totali
        cur.execute("""SELECT COALESCE(SUM(c-1),0), COUNT(*) FROM (
                         SELECT COUNT(*) c FROM nodes
                         WHERE type IN ('Ingrediente','Prodotto')
                         GROUP BY LOWER(name) HAVING COUNT(*)>1) t""")
        copie_extra, nomi_doppi = cur.fetchone()
        cur.close(); conn.close()
        doppioni = [{"nome": r[0], "copie": r[1], "ids": r[2]} for r in righe]
        return jsonify({"ok": True,
                        "nomi_con_doppioni": nomi_doppi,
                        "copie_in_eccesso": copie_extra,
                        "mostrati": len(doppioni),
                        "doppioni": doppioni,
                        "nota": "Sola lettura. 'copie_in_eccesso' = quanti nodi "
                                "sparirebbero deduplicando (tenendone uno per nome). "
                                "La fusione vera va fatta a mano/con disambigua, con backup."})
    except Exception as e:
        try:
            if conn: conn.close()
        except Exception:
            pass
        return jsonify({"errore": _testo_errore(e)}), 500


@bp_gusti_ciqual.route("/admin/ampiezza-candidati")
def ampiezza_candidati():
    """Elenca gli ingredienti del grafo NON ancora mappati in _MATCH, ordinati per uso
    (numero di archi), per guidare le ONDATE di estensione dei match CIQUAL verificati.
    Popolare per priorita' d'uso (principio del revisore), non a tappeto. Sola lettura, secret."""
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    from db import _get_conn, _release_conn
    try:
        limite = int(request.args.get("limite", "150"))
    except ValueError:
        limite = 150
    if limite < 1 or limite > 1000:
        limite = 150
    match_set = sorted(set(k.lower() for k in _MATCH))
    conn = None
    try:
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute(
            """
            SELECT n.name, n.id, COUNT(e.from_id) AS usi
            FROM nodes n
            LEFT JOIN edges e ON (e.from_id = n.id OR e.to_id = n.id)
            WHERE n.type IN ('Ingrediente', 'Prodotto')
              AND LOWER(n.name) <> ALL(%s)
            GROUP BY n.id, n.name
            ORDER BY usi DESC, n.name
            LIMIT %s
            """,
            (match_set, limite),
        )
        candidati = [{"nome": r[0], "id": r[1], "usi": r[2]} for r in cur.fetchall()]
        cur.execute("SELECT COUNT(*) FROM nodes WHERE type IN ('Ingrediente', 'Prodotto')")
        tot = cur.fetchone()[0]
        cur.close()
        return jsonify({
            "totale_ingredienti": tot,
            "gia_mappati_in_match": len(_MATCH),
            "candidati_mostrati": len(candidati),
            "nota": "Ingredienti non in _MATCH, ordinati per n. archi (uso reale). "
                    "Base per le ondate di match CIQUAL verificati a mano, per priorita' d'uso.",
            "candidati": candidati,
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500
    finally:
        try:
            if conn:
                _release_conn(conn)
        except Exception:
            pass
