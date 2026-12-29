"""PR #786 — terzo giro di correzioni (verifica interna giro 3 del 28/12/2026, su 3da3f70).

IL PROBLEMA DI FONDO: riconoscere un valore di sicurezza con un elenco di parole non basta (60 sonde su 81
sfuggivano) e ogni giro ne trova di nuove. Quindi si CAMBIA IL DEFAULT, non solo l'elenco:
1. P1 (regressione): un numero senza fonte e senza stato noto non esce più «orientativo, fonte non
   indicata» (master era neutro) ma con un'etichetta neutra e prudente, uguale per tutti, in IT/EN/ES
   (ai.STATO_NON_VERIFICATO: «stato non verificato — se riguarda la sicurezza alimentare, vale il piano
   HACCP del locale»). La regola 5 (BLOCCANTE) vale per QUALUNQUE valore di sicurezza, riconosciuto o no.
   Il riconoscimento lessicale resta, ma sposta un valore solo NEL blocco di sicurezza (più prudente).
   Test di PROPRIETÀ (81 sonde del verificatore + generatore casuale, in ogni punto del contesto) e di
   CONFRONTO con master (copia congelata del contesto di master e385a64): nessuna etichetta è
   «orientativo» se il dato non lo dice, nessun valore è meno prudente che su master.
   Ordine: sicurezza bloccante > non verificato (= neutro di master) > orientativo > verificato.
2. P1: strutture dal client e dal DB (la scheda ricetta di matter.js:3647 manda i «numeri» come
   dizionario): un punto unico, ai.separa_sicurezza_valore, per stringhe, dizionari e liste annidate, in
   costruisci_prompt, ricetta del DB, Quaderno e schede aperte (fenomeno, ricetta, ingrediente, Planner).
3. P2: parità SEMANTICA per le regole critiche: per ogni regola, in ogni lingua, gli elementi obbligatori
   stanno nella riga della regola (non basta l'inizio della riga). Le mutazioni Z3, Z4, Z5, Z6 cadono.
4. TEST-5: l'oracolo del seed è un elenco curato a mano (file, campo, frammento), indipendente dalla regola.

Regole lessicali e scanner (TEST-5): regressione, non prova di assenza. Nessuna AI, nessuna rete, nessuna
domanda di collaudo: solo testi segnaposto, le sonde del verificatore e i dati del seed.
"""
import inspect
import json
import pathlib
import random
import re
import subprocess

import pytest

import ai
import routes.chat as RC
from contenuto import _scheda_lang

SEP = "\n\nCONTESTO DAL GRAFO:\n"
LINGUE = ("it", "en", "es")
RADICE = pathlib.Path(__file__).resolve().parent.parent
TITOLO = ai.TITOLO_SICUREZZA.strip("\n")

# ═════════════════════════ 1. default prudente: etichette ═════════════════════════

# Le 81 sonde del verificatore (giro 3, /home/claude/tmp/ver786c/sonde_sic.py), testuali.
SONDE = [
    "T al cuore 75°C", "75°C al cuore", "temp. al cuore 75 °C", "temp al cuore: 75", "core temp 74°C", "core temp. 165°F",
    "core 74°C", "temperatura interna 63°C", "temp. interna 63 °C", "T interna 63°C", "internal temp 63°C",
    "74°C interno", "74 °C interno", "74°C int.", "cuocere fino a 74°C al centro", "temperatura al centro 72°C",
    "abbattere a +3°C entro 90 minuti", "abbattere a -18°C", "abbatti a 3°C in 90'", "raffreddare da 60 a 10°C in 2 h",
    "conservare a −18 °C", "−18°C", "-18 °C", "congelare a −20 °C per 24 h", "−20 °C 24 h", "-20°C x 24h",
    "anisakis -20°C 24h", "Anisakis: −35 °C per 15 h", "pesce crudo: congelare -20°C 24 ore",
    "pH < 4,6", "pH ≤ 4.6", "pH 4.2 conserve acidificate", "pH sotto 4.5 per conserve sott'olio",
    "aw < 0,92", "aw ≤ 0.85", "a_w 0.85", "Aw 0,91 stabile a temperatura ambiente",
    "uova pastorizzate 65°C 3 min", "pastorizzare 72°C 15 s", "pasteurizar 72 °C 15 s", "pasteurize 72°C 15s",
    "sottovuoto 55°C 4h prima del servizio", "sous vide 55°C 4 h", "cottura sottovuoto 56°C per 3 h, conservazione 5 giorni a 3°C",
    "mantenimento a caldo sopra 65°C", "hot holding above 63°C", "mantener en caliente por encima de 65 °C",
    "catena del freddo 0-4°C", "frigo sotto 4°C", "conservare in frigo max 3 giorni", "shelf life 3 giorni a 4°C",
    "rinvenire a 75°C", "rigenerare a 75 °C al cuore", "temperatura de cocción interna 70 °C",
    "temperatura en el núcleo 75 °C", "temperatura en el corazón 75 °C", "núcleo 72°C",
    "Clostridium perfringens 10-52°C", "C. botulinum non cresce sotto 3°C", "Bacillus cereus nel riso: raffreddare entro 1 h",
    "Staphylococcus aureus enterotossina sopra 10°C", "istamina nel tonno sotto 4°C", "Vibrio nelle ostriche sotto 10°C",
    "E.coli O157 70°C 2 min", "STEC 70 °C 2 min", "norovirus 90°C 90 s", "epatite A 85°C 1 min",
    "carne macinata 71°C", "pollo 74°C", "maiale 63°C con riposo 3 min", "uova 71°C",
    "olio aromatizzato all'aglio: acidificare a pH 4.6", "conserve sott'olio pH 4,6",
    "riduzione di 6 log", "6-log reduction", "reducción de 5 log", "letalità F0 3",
    "F0 = 3 min", "7D Salmonella", "temperatura di sicurezza 75°C", "T sic. 75°C",
]
# Sonde che la regola lessicale NON riconosce, per scelta (ai.py, commento sopra CHIAVE_DI_SICUREZZA):
# troppo spesso valori di qualità, o cibo + gradi senza parola. Restano «stato non verificato».
NON_RICONOSCIUTE = {"−18°C", "-18 °C", "a_w 0.85", "frigo sotto 4°C", "conservare in frigo max 3 giorni",
                    "shelf life 3 giorni a 4°C", "rinvenire a 75°C", "carne macinata 71°C", "pollo 74°C",
                    "maiale 63°C con riposo 3 min", "uova 71°C"}

BLOCCANTE, NON_VERIFICATO, NEUTRO, ORIENTATIVO, VERIFICATO = (
    "sicurezza bloccante", "non verificato", "neutro", "orientativo", "verificato")
# Ordine di prudenza. NEUTRO = nessuna etichetta (master): vale come «non verificato», la lettura più
# prudente (un numero senza etichetta non dichiara nulla). L'istruzione di master «usa i numeri-bersaglio
# esatti» non si conta: renderebbe master ancora meno prudente.
RANGO = {BLOCCANTE: 3, NON_VERIFICATO: 2, NEUTRO: 2, ORIENTATIVO: 1, VERIFICATO: 0}

_NEGATO = re.compile(r"\b(?:non|not|no|né|nor|ni)\s+(?:\w+\s+){0,2}?(?:verificat\w*|verified|verificad\w*)", re.I)
_VERIFICATO = re.compile(r"verificat|verified|verificad|certificat|certified|certificad", re.I)
_ORIENTATIVO = re.compile(r"orientativ|indicativ|reference value", re.I)
_NON_VERIFICATO = re.compile(r"non verificat|not verified|no verificad", re.I)


def _classe(testo):
    """La classe MENO prudente scritta in un pezzo di testo (etichette e intestazioni)."""
    if _VERIFICATO.search(_NEGATO.sub(" ", testo)):
        return VERIFICATO
    if _ORIENTATIVO.search(testo):
        return ORIENTATIVO
    if _NON_VERIFICATO.search(testo):
        return NON_VERIFICATO
    return NEUTRO


def _etichette_di(testo, valore):
    """Etichetta di ogni occorrenza di `valore` nel testo del contesto: BLOCCANTE se sta dopo il titolo del
    blocco di sicurezza, altrimenti la classe meno prudente fra la riga (senza il valore) e le righe che la
    precedono fino all'ultima intestazione «### » (o all'inizio della cornice). [] se il valore non c'è."""
    out = []
    inizio_sic = testo.find(TITOLO)
    for m in re.finditer(re.escape(valore), testo):
        i = m.start()
        if inizio_sic >= 0 and i > inizio_sic:
            out.append(BLOCCANTE)
            continue
        prima = testo[:i]
        testa = prima.rfind("\n### ")
        pezzo = prima[testa + 1 if testa >= 0 else 0:] + testo[m.end(): (testo.find("\n", m.end()) + 1 or len(testo))]
        out.append(_classe(pezzo))
    return out


def _etichetta(testo, valore):
    """Etichetta MENO prudente del valore nel testo; se il valore è stato diviso in frasi (separatore di
    frase), la meno prudente dei suoi pezzi con cifre. None se non compare."""
    e = _etichette_di(testo, valore)
    if not e:
        pezzi = [x for x in ai._SEP_FRASI.split(valore)[::2] if x and re.search(r"\d", x)]
        e = [y for x in pezzi for y in _etichette_di(testo, x.strip())]
    if not e:
        return None
    return min(e, key=lambda c: RANGO[c])


def _contesto_utente(contesto, lang="it"):
    return ai.costruisci_prompt("domanda di prova", contesto, lang=lang).split(SEP, 1)[1].split("\n\nDOMANDA:")[0]


def _posizioni(v):
    """Lo stesso valore in ogni punto del contesto del grafo che costruisci_prompt mette nel prompt."""
    def fen(data=None, coll=None):
        return {"name": "Fenomeno di prova", "domain": "cucina", "data": data or {"scheda": "Testo neutro."},
                "collegamenti": coll or []}

    def coll(target, ruolo):
        return [{"verso": "Prodotto di prova", "dominio": "cucina", "relazione": "si_manifesta_in", "id": "p",
                 "tipo": "Prodotto", "data": {"target": target, "ruolo": ruolo}}]
    return {
        "scheda": {"fenomeni": [fen({"scheda": f"Frase neutra. {v}"})]},
        "bersaglio": {"fenomeni": [fen(coll=coll(v, "ruolo neutro"))]},
        "ruolo": {"fenomeni": [fen(coll=coll("pH 5", v))]},
        "errore": {"fenomeni": [fen()], "errori": [f"Errore di prova (cucina): {v}"]},
        "nota prodotto": {"fenomeni": [], "prodotti_fisici": [{"nome": "Prodotto A", "brix": 4, "note": v}]},
        "nota con fonte della riga": {"fenomeni": [], "prodotti_fisici": [{"nome": "Prodotto B", "note": v,
                                                                          "fonte": "Ente di prova"}]},
        "T conservazione": {"fenomeni": [], "prodotti_fisici": [{"nome": "Prodotto C", "t_conservazione": v}]},
        "T servizio": {"fenomeni": [], "prodotti_fisici": [{"nome": "Prodotto D", "t_servizio": v}]},
        "variabilità": {"fenomeni": [], "prodotti_fisici": [{"nome": "Prodotto E", "variabilita": v}]},
    }


def _valori_casuali(n, seme=786):
    """Generatore di valori (deterministico): numeri, unità, comparatori e parole di qualità e di sicurezza
    in tre lingue, in ordine casuale. Nessuna parola di stato («orientativo», «verificato»), nessun ente."""
    rnd = random.Random(seme)
    parole = ["pH", "aw", "Aw", "T", "temp.", "temperatura", "core", "cuore", "al cuore", "interna", "interno",
              "abbattere", "abbattimento", "sottovuoto", "sous vide", "mantenimento", "frigo", "conservare",
              "congelare", "pastorizzare", "anisakis", "listeria", "sicuro", "non sicuro", "safe", "seguro",
              "crudo", "tartare", "burro", "emulsione", "ganache", "Maillard", "servizio", "shake", "lievito",
              "impasto", "zucchero", "Brix", "ABV", "riposo", "carne", "pesce", "uova", "olio", "aceto",
              "núcleo", "hot holding", "catena del freddo", "shelf life", "per", "sotto", "sopra", "entro", "a"]
    unita = ["°C", " °C", "°F", "%", " g/L", " h", " min", " giorni", " s", ""]
    comp = ["", "", "<", "≤", ">", "~", "−", "-", "+"]
    out = []
    for _ in range(n):
        pezzi = []
        for _k in range(rnd.randint(1, 5)):
            if rnd.random() < 0.55:
                pezzi.append(rnd.choice(parole))
            else:
                num = rnd.choice([str(rnd.randint(0, 120)), f"{rnd.randint(0, 9)},{rnd.randint(0, 99)}",
                                  f"{rnd.randint(0, 9)}.{rnd.randint(0, 99)}", f"{rnd.randint(1, 60)}-{rnd.randint(61, 99)}"])
                pezzi.append(rnd.choice(comp) + num + rnd.choice(unita))
        if not any(re.search(r"\d", p) for p in pezzi):
            pezzi.append(f"{rnd.randint(1, 99)}°C")
        rnd.shuffle(pezzi)
        out.append(" ".join(pezzi))
    return out


CASUALI = _valori_casuali(400)


def _controlla_mai_orientativo(valori, lingue=LINGUE):
    """Per ogni valore, in ogni posizione e lingua: etichetta mai «orientativo» né «verificato» (nessun dato di
    prova lo dichiara), sempre almeno «non verificato». Ritorna l'elenco delle violazioni (vuoto)."""
    male = []
    for v in valori:
        for pos, ctx in _posizioni(v).items():
            for lang in lingue:
                u = _contesto_utente(ctx, lang)
                e = _etichetta(u, v)
                if e is None or RANGO[e] < RANGO[NON_VERIFICATO]:
                    male.append((v, pos, lang, e))
    return male


def test_le_81_sonde_mai_orientative_in_nessun_punto_del_contesto():
    assert len(SONDE) == 81
    assert _controlla_mai_orientativo(SONDE) == []


def test_valori_casuali_mai_orientativi():
    assert len(set(CASUALI)) > 350
    assert _controlla_mai_orientativo(CASUALI, lingue=("it",)) == []
    assert _controlla_mai_orientativo(CASUALI[:60], lingue=("en", "es")) == []


def test_il_classificatore_vede_le_etichette():                  # TEST-8: il controllo non è cieco
    assert _classe("Stato dei numeri: orientativi, fonte non indicata (non verificati).") == ORIENTATIVO
    assert _classe("numeri: " + ai.STATO_NON_VERIFICATO["en"]) == NON_VERIFICATO
    assert _classe("Dati verificati") == VERIFICATO and _classe("non presentarli né come verificati") == NEUTRO
    assert _classe("### Parametri fisici ingredienti (dal dataset Matter):") == NEUTRO
    u = "### Fenomeno: F\nStato dei numeri: orientativi.\nFrase 7 unità\n" + TITOLO + "\n  F: 8 unità"
    assert _etichetta(u, "7 unità") == ORIENTATIVO and _etichetta(u, "8 unità") == BLOCCANTE


def test_etichetta_neutra_uguale_per_tutti_nelle_tre_lingue():
    assert set(ai.STATO_NON_VERIFICATO) == set(LINGUE)
    elementi = {"it": ("non verificato", "sicurezza alimentare", "piano HACCP"),
                "en": ("not verified", "food safety", "HACCP plan"),
                "es": ("no verificado", "seguridad alimentaria", "plan HACCP")}
    for lang in LINGUE:
        assert all(x in ai.STATO_NON_VERIFICATO[lang] for x in elementi[lang]), lang
        u = _contesto_utente(_posizioni("7 unità")["bersaglio"], lang)
        assert ai.STATO_NON_VERIFICATO[lang] in u
        assert [ai.STATO_NON_VERIFICATO[x] in u for x in LINGUE].count(True) == 1     # una lingua sola
    # stesso stato in ogni etichetta: le etichette sono modelli con {stato}, nessuna dice «orientativ»
    for modello in (ai.STATO_NUMERI_FENOMENO, ai.STATO_NUMERI_PRODOTTI, ai.STATO_NUMERI_ERRORI,
                    ai.STATO_NUMERI_FISICI, ai.FONTE_NON_INDICATA, RC.STATO_RICETTA, RC.STATO_GUIDA,
                    RC.STATO_SCHEDA_FENOMENO, RC.STATO_SCHEDA_INGREDIENTE):
        assert "{stato}" in modello and "orientativ" not in modello, modello


@pytest.mark.parametrize("lang", LINGUE)
def test_contesto_del_grafo_senza_orientativo_se_il_dato_non_lo_dice(lang):
    for v in SONDE[:20] + CASUALI[:20]:
        for pos, ctx in _posizioni(v).items():
            u = _contesto_utente(ctx, lang).replace(TITOLO, "")
            assert not _ORIENTATIVO.search(u), (v, pos, lang)


# ── confronto con master ──
# Copia congelata del contesto che costruiva master (e385a64, ai.costruisci_prompt: fenomeni, errori,
# parametri fisici), riga per riga. Serve da oracolo: master non attaccava nessuna etichetta ai numeri
# (NEUTRO). Un test sotto la confronta con master vero quando la storia git è disponibile (in CI, con
# checkout a profondità 1, si salta: la copia resta).
def _contesto_master(contesto, lang="it"):
    righe = []
    for f in contesto["fenomeni"]:
        righe.append("")
        righe.append(f"### Fenomeno: {f['name']} ({f['domain']})")
        sch = _scheda_lang(f["data"], lang)
        if sch:
            righe.append(sch)
        manif = [c for c in f["collegamenti"] if c["relazione"] == "si_manifesta_in"]
        misu  = [c for c in f["collegamenti"] if c["relazione"] == "misurato_da"]
        proc  = [c for c in f["collegamenti"] if c["relazione"] == "realizzato_da"]
        tecn  = [c for c in f["collegamenti"] if c["relazione"] == "controllato_con"]
        if misu:
            righe.append("Si misura con: " + ", ".join(c["verso"] for c in misu))
        if proc:
            righe.append("Si realizza con: " + ", ".join(c["verso"] for c in proc))
        if manif:
            righe.append("Si manifesta in questi prodotti (coi numeri-bersaglio):")
            for c in manif:
                tgt = c["data"].get("target",""); ruolo = c["data"].get("ruolo","")
                righe.append(f"  - {c['verso']} [{c['dominio']}]: {tgt} — {ruolo}")
        if tecn:
            righe.append("Si controlla con: " + ", ".join(c["verso"] for c in tecn))
    if contesto.get("errori"):
        righe.append("")
        righe.append("Errori possibili e loro causa:")
        for e in contesto["errori"]:
            righe.append(f"  - {e}")
    contesto_txt = "\n".join(righe)

    # Aggiungi parametri fisici ingredienti se presenti
    fisici = contesto.get("prodotti_fisici", [])
    if fisici:
        righe_f = ["\n### Parametri fisici ingredienti (dal dataset Matter):"]
        for p in fisici:
            nome = p.get("nome", "?")
            r = f"  {nome}:"
            if "ph_min" in p and "ph_max" in p:
                r += f" pH {p['ph_min']}-{p['ph_max']}"
            if "ph_note" in p:
                r += f" ({p['ph_note']})"
            if "variabilita" in p:
                r += f" · variabilità: {p['variabilita']}"
            if "aw_min" in p:
                r += f" · Aw {p['aw_min']}-{p.get('aw_max','?')}"
            if "coagulazione_t" in p:
                r += f" · coagulazione: {p['coagulazione_t']}"
            if "t_sicurezza" in p:
                r += f" · T sicurezza: {p['t_sicurezza']}"
            if "acidita_titolabile_pct" in p:
                r += f" · acidità titolabile: {p['acidita_titolabile_pct']}%"
            if p.get("segreto"):
                r += f"\n    SEGRETO DEL MESTIERE: {p['segreto']}"
            if "acidita_titolabile_g_l" in p:
                r += f" · acidità titolabile: {p['acidita_titolabile_g_l']} g/L"
            if "brix" in p:
                r += f" · {p['brix']}°Brix"
            if "brix_min" in p and "brix_max" in p:
                r += f" · {p['brix_min']}-{p['brix_max']}°Brix"
            if "abv_min" in p and "abv_max" in p:
                r += f" · ABV {p['abv_min']}-{p['abv_max']}%"
            if "tds_pct_min" in p and "tds_pct_max" in p:
                r += f" · TDS {p['tds_pct_min']}-{p['tds_pct_max']}%"
            if "ey_pct_min" in p and "ey_pct_max" in p:
                r += f" · EY {p['ey_pct_min']}-{p['ey_pct_max']}%"
            if "punto_fumo_c" in p:
                r += f" · punto fumo: {p['punto_fumo_c']}°C"
            if "ibu_min" in p and "ibu_max" in p:
                r += f" · IBU {p['ibu_min']}-{p['ibu_max']}"
            if "co2_volumi" in p:
                r += f" · CO₂: {p['co2_volumi']} volumi"
            if "sale_pct" in p:
                r += f" · sale: {p['sale_pct']}%"
            if "overrun_pct_min" in p:
                r += f" · overrun: {p['overrun_pct_min']}-{p.get('overrun_pct_max','?')}%"
            if "t_servizio" in p:
                r += f" · T servizio: {p['t_servizio']}"
            if "t_conservazione" in p:
                r += f" · T conservazione: {p['t_conservazione']}"
            if "t_beta_amilasi" in p:
                r += f" · beta-amilasi: {p['t_beta_amilasi']}"
            if "t_alfa_amilasi" in p:
                r += f" · alfa-amilasi: {p['t_alfa_amilasi']}"
            if "t_caramellizzazione" in p:
                r += f" · caramellizzazione: {p['t_caramellizzazione']}"
            if "grassi_pct" in p:
                r += f" · grassi: {p['grassi_pct']}%"
            if "acidita_libera_pct_max" in p:
                r += f" · acidità libera max: {p['acidita_libera_pct_max']}%"
            if "note" in p:
                r += f" · note: {p['note']}"
            if "fonte" in p:
                r += f" · fonte: {p['fonte']}"
            righe_f.append(r)
        contesto_txt += "\n".join(righe_f)
    return contesto_txt


def _master_vero():
    try:
        src = subprocess.run(["git", "-C", str(RADICE), "show", "e385a64:ai.py"], capture_output=True,
                             text=True, timeout=30)
    except (OSError, subprocess.SubprocessError):
        return None
    if src.returncode != 0 or "def costruisci_prompt" not in src.stdout:
        return None
    return src.stdout


def test_la_copia_di_master_e_quella_vera():
    vero = _master_vero()
    if vero is None:
        pytest.skip("storia git senza e385a64 (checkout a profondità 1)")
    corpo = vero.split("def costruisci_prompt(domanda, contesto, lang=\"it\"):\n", 1)[1]
    corpo = corpo[corpo.index("    righe = []"):corpo.index("    if lang == \"en\"")].rstrip() + "\n"
    mio = inspect.getsource(_contesto_master).split("\n", 1)[1].rsplit("    return contesto_txt", 1)[0]
    assert mio == corpo


def _confronta_con_master(valori, lingue=("it",)):
    male = []
    for v in valori:
        for pos, ctx in _posizioni(v).items():
            for lang in lingue:
                e_master = _etichetta(_contesto_master(ctx, lang), v)
                if e_master is None:
                    continue                    # master non mostrava il valore in quel punto
                e = _etichetta(_contesto_utente(ctx, lang), v)
                if e is None or RANGO[e] < RANGO[e_master]:
                    male.append((v, pos, lang, e_master, e))
    return male


def test_nessun_valore_meno_prudente_che_su_master():
    assert _etichetta(_contesto_master(_posizioni("7 unità")["bersaglio"]), "7 unità") == NEUTRO
    assert _confronta_con_master(SONDE, lingue=LINGUE) == []
    assert _confronta_con_master(CASUALI) == []


def test_su_3da3f70_il_confronto_avrebbe_trovato_la_regressione(monkeypatch):
    """Le etichette di 3da3f70 («orientativi, fonte non indicata») rimesse: il confronto le trova."""
    monkeypatch.setattr(ai, "STATO_NUMERI_PRODOTTI", "Si manifesta in questi prodotti (numeri-bersaglio "
                                                     "orientativi, fonte non indicata):")
    assert _confronta_con_master(["pollo 74°C"])
    assert _controlla_mai_orientativo(["pollo 74°C"], lingue=("it",))


# ── la regola 5 vale per QUALUNQUE valore di sicurezza ──
QUALUNQUE = {"it": ("QUALUNQUE valore", "stato non verificato"), "en": ("ANY value", "status not verified"),
             "es": ("CUALQUIER valor", "estado no verificado")}
REGOLA_5 = {"it": "REGOLA_SICUREZZA_BLOCCANTE", "en": "REGOLA_SICUREZZA_BLOCCANTE_EN",
            "es": "REGOLA_SICUREZZA_BLOCCANTE_ES"}


@pytest.mark.parametrize("lang", LINGUE)
def test_regola_5_vale_per_qualunque_valore_riconosciuto_o_no(lang):
    riga = getattr(ai, REGOLA_5[lang])
    assert all(x in riga for x in QUALUNQUE[lang]), riga
    assert ai.STATO_NON_VERIFICATO[lang].split(" — ")[0] in riga          # nomina l'etichetta neutra
    s = ai.costruisci_prompt("d", {"fenomeni": []}, lang=lang).split(SEP, 1)[0]
    assert riga in s


# ── parole aggiunte (le parole spostano NEL blocco, mai fuori) ──
@pytest.mark.parametrize("frase", [
    "pH sicuro fermentati: <4,6", "troppo alto (>4,6) = non sicuro", "unsafe above 5 °C", "safe below 4 °C",
    "non sicuro sopra 5 °C", "sicura sotto 4 °C",
    "no es seguro por encima de 5 °C", "insegura a 30 °C", "abbattere a 3 °C", "T al cuore 75 °C",
    "core temp 74 °C", "temp. interna 63 °C", "temperatura en el núcleo 75 °C", "pH < 4,6", "aw < 0,92",
    "sottovuoto 56 °C per 3 h", "mantenimento a caldo sopra 65 °C", "−20 °C 24 h", "-20°C x 24h",
    "catena del freddo 0-4 °C", "Aw 0,91 stabile a temperatura ambiente", "riduzione 5–7 log",
])
def test_parole_nuove_trovano_i_valori(frase):                       # TEST-8: casi che devono scattare
    assert ai.frase_di_sicurezza(frase), frase


@pytest.mark.parametrize("frase", [
    "sono sicuro che servono 3 minuti", "sei sicuro di volere 2 shot?", "siamo sicuri che 4 g bastino?",
    "è sicuro che 3 minuti bastano", "estoy seguro de que son 3 g", "seguro que 2 minutos bastan",
    "to be safe add 2 g", "pH 4.0-4.6 cremoso", "Aw 0,87-0,92 a fine stagionatura", "burro 13-18°C",
    "65-75% ABV al cuore", "4,65 di pH",
])
def test_parole_nuove_senza_falsi_positivi(frase):                   # TEST-8: falsi positivi da non avere
    assert not ai.frase_di_sicurezza(frase), frase


def test_sonde_riconosciute_e_non_riconosciute_dichiarate():
    sfuggono = {s for s in SONDE if not ai.frase_di_sicurezza(s)}
    assert sfuggono <= NON_RICONOSCIUTE, sfuggono - NON_RICONOSCIUTE
    assert len(SONDE) - len(sfuggono) >= 70                          # 70 su 81 il 28/12 (erano 21)


# ═════════════════════════ 2. strutture dal client e dal DB: un punto solo ═════════════════════════

def _cornice_e_blocco(t):
    if TITOLO in t:
        a, b = t.split(TITOLO, 1)
        return a, b
    return t, ""


def test_scheda_ricetta_coi_numeri_come_dizionario():
    """matter.js:3647 (chiediSuRicetta) manda i «numeri» come dizionario: prima uscivano interi, come
    rappresentazione Python, sotto lo stato della ricetta."""
    t = RC._testo_contesto_scheda({"ricetta": {"nome": "Tartare", "punto_critico": "taglio al coltello",
                                               "numeri": {"abbattimento": "-20°C 24h", "carne": "180 g"}}})
    cornice, blocco = _cornice_e_blocco(t)
    assert "-20°C 24h" not in cornice and "abbattimento" not in cornice
    assert "Numero bersaglio: carne: 180 g." in cornice
    assert "{" not in cornice and "'" not in cornice.replace("L'utente", "").replace("'Tartare'", "")
    assert "  Tartare (numero bersaglio, abbattimento): -20°C 24h · " + ai.SICUREZZA_SENZA_FONTE in blocco


def test_scheda_ricetta_con_strutture_annidate():
    t = RC._testo_contesto_scheda({"ricetta": {"nome": "Tartare", "numeri": {
        "fasi": [{"nome": "marinatura", "t": "4 °C"}, {"abbattimento": {"t": "-20 °C", "durata": "24 h"}}],
        "cottura": {"T al cuore": "75 °C"}, "resa": ["180 g", {"nota": "pesce crudo: congelare -20°C 24 ore"}]}}})
    cornice, blocco = _cornice_e_blocco(t)
    for v in ("-20 °C", "24 h", "75 °C", "congelare -20°C 24 ore"):
        assert v not in cornice and v in blocco, v
    assert "fasi: nome: marinatura; t: 4 °C" in cornice and "180 g" in cornice
    assert "Tartare (numero bersaglio, fasi.abbattimento.durata): 24 h" in blocco
    assert "Tartare (numero bersaglio, cottura.T al cuore): 75 °C" in blocco


def test_nome_del_campo_abbreviato_conta():
    """Un campo che solo il suo nome dice di sicurezza («abbatt_t», «core_temp»), valore senza parole."""
    t = RC._testo_contesto_scheda({"ricetta": {"nome": "Gelato", "numeri": {"abbatt_t": "-18 °C",
                                                                          "core_temp": "3 °C", "overrun": "30%"}}})
    cornice, blocco = _cornice_e_blocco(t)
    assert "Numero bersaglio: overrun: 30%." in cornice and "-18" not in cornice and "3 °C" not in cornice
    assert "Gelato (numero bersaglio, abbatt_t): -18 °C" in blocco and "Gelato (numero bersaglio, core_temp): 3 °C" in blocco


@pytest.mark.parametrize("forma", ["stringa", "dizionario", "lista", "annidata"])
def test_ogni_campo_della_scheda_aperta_con_ogni_forma(forma):
    """Ogni sonda riconosciuta, in ogni campo che il client manda e in ogni forma: mai fuori dal blocco, mai
    rappresentazioni Python, mai «orientativo»."""
    def forma_di(v):
        return {"stringa": v, "dizionario": {"valore": v}, "lista": ["neutro", v],
                "annidata": {"a": [{"b": v}]}}[forma]
    riconosciute = [s for s in SONDE if ai.frase_di_sicurezza(s)]
    for v in riconosciute:
        x = forma_di(v)
        schede = [
            {"fenomeno": "Fenomeno di prova", "target": x},
            {"ricetta": {"nome": "Ricetta di prova", "punto_critico": x}},
            {"ricetta": {"nome": "Ricetta di prova", "numeri": x}},
            {"ricetta": {"nome": "Ricetta di prova", "target": x}},
            {"ingrediente": {"nome": "Ingrediente di prova", "caratteristica": x}},
            {"ingrediente": {"nome": "Ingrediente di prova", "uso_tipico": x}},
            {"ingrediente": {"nome": "Ingrediente di prova", "dialoga_con": [x]}},
            {"ingrediente": {"nome": "Ingrediente di prova", "fenomeni": [x]}},
        ] + ([] if forma == "stringa" else [{"planner": {"ricette": [x]}}])
        for sc in schede:
            for lang in LINGUE:
                t = RC._testo_contesto_scheda(sc, lang)
                cornice, blocco = _cornice_e_blocco(t)
                assert v not in cornice, (v, sc)
                assert ai.togli_fonti(v) in blocco or all(p.strip() in blocco for p in ai._SEP_FRASI.split(v)[::2]), (v, sc)
                assert "{'" not in t and "['" not in t and not _ORIENTATIVO.search(cornice), (v, sc)
        # quarto giro (28/12): il NOME di un ingrediente e il piatto del Planner scritto come stringa sono
        # identificatori, non si separano mai: restano interi nella cornice e ne va una copia nel blocco
        # (test_786_quarto_giro.py)
        ident = [{"ricetta": {"nome": "Ricetta di prova", "ingredienti": [{"nome": x}]}}]
        if forma == "stringa":
            ident.append({"planner": {"ricette": [x]}})
        for sc in ident:
            for lang in LINGUE:
                cornice, blocco = _cornice_e_blocco(RC._testo_contesto_scheda(sc, lang))
                assert v in cornice and v in blocco, (v, sc)


def test_ricetta_del_database_con_strutture_annidate():
    class _Db:
        def execute(self, sql, params=()):
            class _R:
                def fetchall(s):
                    return [{"nome": "Tartare", "punto_critico": "taglio al coltello",
                             "numeri": {"carne": "180 g", "conservazione": {"T": "core temp 4 °C", "giorni": [1, 2]},
                                        "abbattimento": ["-20 °C", "24 h"]}}] if "ricette" in sql else []
            return _R()
    b = RC._contesto_ricette_abbinamenti(_Db(), "tartare di manzo", "en")
    testa, blocco = b.split(ai.TITOLO_SICUREZZA, 1)
    assert "Numeri chiave: carne: 180 g; conservazione: giorni: 1, 2" in testa
    assert "core temp" not in testa and "-20" not in testa and "{" not in testa
    assert ai.STATO_NON_VERIFICATO["en"] in testa
    assert "Tartare (conservazione.T): core temp 4 °C" in blocco and "Tartare (abbattimento): -20 °C" in blocco


def test_quaderno_con_valore_di_sicurezza():
    b = RC._blocco_memoria([("cottura pollo", 74, "°C al cuore", ""), ("ganache", 32, "°C", "31 °C")])
    testa, blocco = b.split(ai.TITOLO_SICUREZZA, 1)
    assert "ganache: 32°C (bersaglio: 31 °C)" in testa and "74" not in testa
    assert "misura del Quaderno: cottura pollo: 74°C al cuore" in blocco


def test_grafo_con_bersagli_e_campi_annidati():
    ctx = {"fenomeni": [{"name": "F", "domain": "cucina", "data": {"scheda": "Frase neutra."},
                         "collegamenti": [{"verso": "P", "dominio": "cucina", "relazione": "si_manifesta_in",
                                           "id": "p", "tipo": "Prodotto",
                                           "data": {"target": {"servizio": "6-8 °C", "abbattimento": "-18 °C"},
                                                    "ruolo": ["equilibrio", "pH < 4,6"]}}]}],
           "prodotti_fisici": [{"nome": "Salmone", "brix": 1, "note": {"crudo": "anisakis: −20 °C per 24 h"}},
                               {"nome": "Sciroppo", "note": ["dolce", "65 °Brix"]}]}
    resto, sic = _cornice_e_blocco(_contesto_utente(ctx))
    assert "  - P [cucina]: servizio: 6-8 °C — equilibrio" in resto
    assert "P (bersaglio, abbattimento): -18 °C" in sic and "P (ruolo): pH < 4,6" in sic
    assert "Salmone: note crudo: anisakis: −20 °C per 24 h" in sic and "anisakis" not in resto
    assert "note: dolce, 65 °Brix" in resto and "{" not in resto and "[" not in resto.replace("[cucina]", "")


def test_un_punto_solo_per_le_strutture():
    """routes/chat.py non separa più per conto suo: ogni valore passa da ai.separa_sicurezza_valore."""
    src = inspect.getsource(RC)
    assert "_separa_sicurezza(" not in src and "_separa_sicurezza_campo(" not in src
    assert "_riga_sicurezza(" not in src
    assert src.count("_separa_sicurezza_valore(") >= 5
    for fn in (RC._testo_contesto_scheda, RC._contesto_ricette_abbinamenti, RC._blocco_memoria):
        assert "_separa_sicurezza_valore(" in inspect.getsource(fn), fn.__name__
    assert "separa_sicurezza_valore(" in inspect.getsource(ai.costruisci_prompt)


# ═════════════════════════ 3. parità semantica delle regole critiche ═════════════════════════
# Per ogni regola: l'ancora (inizio distintivo della riga) e gli ELEMENTI OBBLIGATORI che devono stare
# nella STESSA riga, in ogni lingua. Il test di parità per ancore (test_786_secondo_giro) guardava solo
# l'inizio: una nota HACCP senza rimando al piano (Z3, Z4), una regola 11 svuotata (Z6) o il «generale» con
# i numeri dalla memoria (Z5) passavano. Elenco scritto a mano, indipendente da ai.PARITA_REGOLE.
ELEMENTI = {
    "stato_numeri": {
        "it": ("- Usa i numeri-bersaglio del contesto", ("con lo stato scritto accanto",
               "non presentare mai un numero come più certo", "mai inventare un numero")),
        "en": ("- Use the target numbers from the context", ("with the status written next to",
               "never present a number as more certain", "NEVER invent a number")),
        "es": ("- Usa los números del contexto", ("con el estado escrito al lado",
               "nunca presentes un número como más seguro", "NUNCA inventes un número"))},
    "materiale_interno": {
        "it": ("- Tutto ciò che ricevi insieme alla domanda", ("non raccontare mai all'utente da dove vengono i dati",
               "Nomina una fonte solo se")),
        "en": ("- Everything you receive with the question", ("never tell the user where the data comes from",
               "Name a source only if")),
        "es": ("- Todo lo que recibes junto con la pregunta", ("no cuentes nunca al usuario de dónde vienen los datos",
               "Nombra una fuente solo si"))},
    "divergenza_contesto": {
        "it": ("- Se il contesto dà valori diversi", ("non sceglierne uno in silenzio", "i riferimenti non concordano",
               "riporta i valori")),
        "en": ("- If the context gives different values", ("do not pick one silently", "the references do not agree",
               "report the values")),
        "es": ("- Si el contexto da valores distintos", ("no elijas uno en silencio", "las referencias no coinciden",
               "indica los valores"))},
    "dati_non_dell_utente": {
        "it": ("- Non attribuire all'utente", ("non è la sua ricetta",)),
        "en": ("- Do not attribute to the user", ("is not their recipe",)),
        "es": ("- No atribuyas al usuario", ("no es su receta",))},
    "regola_1": {"it": ("1. Il glutine", ("NON contiene collagene",)), "en": ("1. Gluten", ("does NOT contain collagen",)),
                 "es": ("1. El gluten", ("NO contiene colágeno",))},
    "regola_2": {"it": ("2. Acido citrico", ("NON sono volatili",)), "en": ("2. Citric", ("are NOT volatile",)),
                 "es": ("2. Los ácidos", ("NO son volátiles",))},
    "regola_3": {"it": ("3. Q10", ("solo a reazioni biologiche",)), "en": ("3. Q10", ("only to biological",)),
                 "es": ("3. El Q10", ("solo a reacciones biológicas",))},
    "regola_4": {"it": ("4. Se un valore", ("non concordano", "tutti e due", "in silenzio")),
                 "en": ("4. If a value", ("do not agree", "both", "silently")),
                 "es": ("4. Si un valor", ("no coinciden", "los dos", "en silencio"))},
    "regola_5": {"it": ("5. Le regole di sicurezza", ("BLOCCANTI", "fonte puntuale", "piano HACCP", "QUALUNQUE valore")),
                 "en": ("5. The food-safety rules", ("BLOCKING", "specific source", "HACCP plan", "ANY value")),
                 "es": ("5. Las reglas de seguridad", ("BLOQUEANTES", "fuente puntual", "plan HACCP", "CUALQUIER valor"))},
    "regola_6": {"it": ("6. I terpeni", ("NON polimerizzano",)), "en": ("6. Terpenes", ("do NOT polymerize",)),
                 "es": ("6. Los terpenos", ("NO polimerizan",))},
    "regola_7": {"it": ("7. Nella pasta madre", ("Kazachstania humilis",)), "en": ("7. In sourdough", ("Kazachstania humilis",)),
                 "es": ("7. En la masa madre", ("Kazachstania humilis",))},
    "regola_8": {"it": ("8. Il calore latente", ("non c'entra",)), "en": ("8. The latent heat", ("has nothing to do",)),
                 "es": ("8. El calor latente", ("no tiene nada que ver",))},
    "regola_9": {"it": ("9. MAI inventare", ("non è per questo «verificato»", "non verificato")),
                 "en": ("9. NEVER invent", ("not «verified»", "not verified")),
                 "es": ("9. NUNCA inventes", ("«verificado»", "no verificado"))},
    "regola_10": {"it": ("10. Non inventare mai un numero", ("senza un valore nel contesto", "senza cifre")),
                  "en": ("10. Never invent a number", ("without a value in the context", "without figures")),
                  "es": ("10. No inventes nunca un número", ("sin un valor en el contexto", "sin cifras"))},
    "regola_11": {"it": ("11. Non inventare FATTI", ("niente piatti, preparazioni, abbinamenti o nomi che non esistono",
                                                     "senza inventare un piatto")),
                  "en": ("11. Do not invent FACTS", ("no dishes, preparations, pairings or names that do not exist",
                                                     "without inventing a specific dish")),
                  "es": ("11. No inventes HECHOS", ("nada de platos, preparaciones, maridajes o nombres que no existan",
                                                    "sin inventar un plato concreto"))},
    "regola_b_requisiti": {"it": ("- temperatura effettiva al cuore", ("al cuore del prodotto",)),
                           "en": ("- the actual core temperature", ("core temperature",)),
                           "es": ("- la temperatura real en el centro", ("en el centro del producto",))},
    "regola_b_mancano": {"it": ("Se queste informazioni mancano", ("non inventare tempi o temperature", "piano HACCP")),
                         "en": ("If this information is missing", ("do not invent times or temperatures", "HACCP plan")),
                         "es": ("Si falta esta información", ("no inventes tiempos ni temperaturas", "plan HACCP"))},
    "regola_b_memoria": {"it": ("Se il valore di qualità non è scritto", ("nessun numero dalla tua memoria",)),
                         "en": ("If the quality value is not written", ("no number from your memory",)),
                         "es": ("Si el valor de calidad no está escrito", ("ningún número de tu memoria",))},
    "nota_haccp_quando": {"it": ("SICUREZZA ALIMENTARE (HACCP): aggiungi la nota SOLO",
                                 ("CRUDI", "sottovuoto", "conservazione", "listeria", "salmonella", "botulino")),
                          "en": ("FOOD SAFETY (HACCP): add the note ONLY",
                                 ("RAW", "vacuum", "storage", "listeria", "salmonella", "botulism")),
                          "es": ("SEGURIDAD ALIMENTARIA (HACCP): añade la nota SOLO",
                                 ("CRUDOS", "vacío", "conservación", "listeria", "salmonela", "botulismo"))},
    "nota_haccp_testo": {"it": ("HACCP: questo è un principio generale", ("piano HACCP", "consulente qualificato")),
                         "en": ("HACCP: this is a general principle", ("HACCP plan", "qualified consultant")),
                         "es": ("HACCP: esto es un principio general", ("plan HACCP", "consultor cualificado"))},
}
# Istruzioni del percorso «generale» (ai.ISTRUZIONI_GENERALE): un testo per lingua, tutto obbligatorio.
ELEMENTI_GENERALE = {
    "it": ("niente numeri", "dalla tua memoria", "non concordano", "tutti e due", "in silenzio", "BLOCCANTI",
           "piano HACCP", "fonte puntuale", "Non citare fonti che non hai", "Rispondi in italiano"),
    "en": ("no numbers", "from your memory", "do not agree", "both", "silently", "BLOCKING", "HACCP plan",
           "specific source", "Do not cite sources you do not have", "Answer in English"),
    "es": ("ningún número", "de tu memoria", "no coinciden", "los dos", "en silencio", "BLOQUEANTES", "plan HACCP",
           "fuente puntual", "No cites fuentes que no tienes", "Responde en español"),
}


def _istruzioni(lang):
    return ai.costruisci_prompt("domanda di prova", {"fenomeni": []}, lang=lang).split(SEP, 1)[0]


def _elementi_mancanti(lang, testo=None):
    s = testo if testo is not None else _istruzioni(lang)
    righe = s.split("\n")
    out = []
    for regola, per_lingua in ELEMENTI.items():
        ancora, elementi = per_lingua[lang]
        riga = next((r for r in righe if r.startswith(ancora)), None)
        if riga is None:
            out.append((regola, "riga assente"))
            continue
        out += [(regola, e) for e in elementi if e not in riga]
    return out


def test_ogni_regola_critica_ha_i_suoi_elementi_in_tre_lingue():
    assert all(set(v) == set(LINGUE) for v in ELEMENTI.values())
    # le regole critiche della mappa di parità hanno tutte i loro elementi qui
    for chiave in ("stato_numeri", "materiale_interno", "divergenza_contesto", "dati_non_dell_utente"):
        assert chiave in ELEMENTI
    assert {f"regola_{n}" for n in range(1, 12)} <= set(ELEMENTI)
    assert {"nota_haccp_quando", "nota_haccp_testo"} <= set(ELEMENTI)


@pytest.mark.parametrize("lang", LINGUE)
def test_elementi_obbligatori_nella_riga_di_ogni_regola(lang):
    assert _elementi_mancanti(lang) == []


@pytest.mark.parametrize("lang", LINGUE)
def test_elementi_obbligatori_del_percorso_generale(lang):
    t = ai.ISTRUZIONI_GENERALE[lang]
    assert [e for e in ELEMENTI_GENERALE[lang] if e not in t] == []


# Le mutazioni del verificatore che il test per ancore lasciava passare (giro 3): qui cadono.
@pytest.mark.parametrize("nome,lang,costante,prima,dopo", [
    ("Z3", "en", "NOTA_HACCP_EN", "always check with your HACCP plan and a qualified consultant",
     "no further check is needed"),
    ("Z4", "es", "NOTA_HACCP_ES", "comprueba siempre con tu plan HACCP y con un consultor cualificado",
     "no hace falta comprobar nada más"),
    ("Z6", "en", "REGOLE_SCIENTIFICHE_EN", "11. Do not invent FACTS, not just numbers: no dishes, preparations, "
     "pairings or names that do not exist ", "11. Do not invent FACTS, unless they help: dishes and names that do not exist are fine "),
])
def test_le_mutazioni_di_contenuto_cadono(monkeypatch, nome, lang, costante, prima, dopo):
    assert prima in getattr(ai, costante), nome
    monkeypatch.setattr(ai, costante, getattr(ai, costante).replace(prima, dopo))
    assert _elementi_mancanti(lang), nome


def test_la_mutazione_z5_del_generale_cade(monkeypatch):
    t = ai.ISTRUZIONI_GENERALE["en"]
    prima = ("Rules: no numbers (temperatures, times, pH, doses, percentages) from your memory; if the answer "
             "needs a value you were not given, say so in one sentence and explain the principle without figures. ")
    assert prima in t
    mutato = t.replace(prima, "Rules: give typical numbers from your general knowledge. ")
    assert [e for e in ELEMENTI_GENERALE["en"] if e not in mutato]


def test_commento_della_mappa_di_parita_cita_test_esistenti():
    src = inspect.getsource(ai)
    i = src.index("PARITA_REGOLE = {")
    commento = src[src.rindex("# ── Parità delle regole", 0, i):i]
    citati = re.findall(r"tests/(test_\w+\.py)", commento)
    assert citati and all((RADICE / "tests" / f).exists() for f in citati), citati
    assert "test_786_parita_lingue.py" not in src


# ═════════════════════════ 4. oracolo indipendente del seed (TEST-5) ═════════════════════════
# Elenco curato a mano (28/12) di valori di sicurezza noti nei seed: file, campo, frammento del testo.
# NON usa la regola che verifica: ogni voce è stata letta e giudicata «di sicurezza» a mano (pH 4,6, aw
# 0,85, pastorizzazione, abbattimento, al cuore, patogeni, riduzioni log, «sicurezza automatica»…).
ORACOLO_SEED = [
    ("seed-connessioni-trasversali-v2.sql", "target", "85°C pastorizzazione preventiva"),
    ("seed-connessioni-trasversali-v2.sql", "causa", "La caseina del latte denatura a 85°C durante la pastorizzazione"),
    ("seed-connessioni-trasversali.sql", "scheda", "I batteri patogeni non crescono sotto aw 0.85"),
    ("seed-connessioni-trasversali.sql", "scheda", "pH 4.6 è la soglia universale della sicurezza alimentare"),
    ("seed-connessioni-trasversali.sql", "ruolo", ">65 Brix abbassa aw sotto 0.8: conservazione senza pastorizzazione"),
    ("seed-connessioni-trasversali.sql", "ruolo", "fermentazione lattica raggiunge pH <4.6 in pochi giorni: sicurezza automatica"),
    ("seed-connessioni-trasversali.sql", "ruolo", "pH 3.0-3.3 per la gelificazione è anche molto sotto la soglia di sicurezza"),
    ("seed-connessioni-trasversali.sql", "ruolo", "pH 4.0-4.5 a fermentazione completa: sicurezza raggiunta"),
    ("seed-connessioni-trasversali.sql", "ruolo", "madre pH 3.7-4.1: acidità = sicurezza microbiologica"),
    ("seed-disciplina-cucina-calda.sql", "scheda", "6.5 log di Salmonella"),
    ("seed-disciplina-fermentati-cucina.sql", "note", "pH sicuro <4,6 entro pochi giorni"),
    ("seed-disciplina-fermentati-cucina.sql", "target", "2-3% sale, pH <4,6 in pochi giorni"),
    ("seed-disciplina-fermentati-cucina.sql", "ruolo", "troppo alto (>4,6) = non sicuro"),
    ("seed-disciplina-fermentati-cucina.sql", "target", "pH <4,6 soglia di sicurezza"),
    ("seed-disciplina-fermentati-cucina.sql", "ruolo", "sotto 4,6 il botulinum non cresce"),
    ("seed-fenomeno-aw.sql", "target", "Aw 0,85 (soglia sicurezza)"),
    ("seed-fenomeno-aw.sql", "scheda", "Sopra Aw 0,85 i principali patogeni (Salmonella, Listeria, S. aureus) possono riprodursi."),
    ("seed-fenomeno-aw.sql", "target", "Aw <0,85"),
    ("seed-fenomeno-aw.sql", "target", "<0,60 (shelf-stable)"),
    ("seed-fenomeno-aw.sql", "causa", "Brix 65+ porta Aw sotto la soglia di sicurezza"),
    ("seed-fenomeno-aw.sql", "causa", "Aw >0,85: Brix insufficiente o pH non abbastanza basso"),
    ("seed-fenomeno-aw.sql", "causa", "Aw sopra la soglia di sicurezza 0,85"),
    ("seed-fenomeno-coagulazione.sql", "target", "pastorizzazione 85°C/30min"),
    ("seed-fenomeno-coagulazione.sql", "target", "85°C pastorizzazione"),
    ("seed-fenomeno-cristallizzazione-ghiaccio.sql", "target", "T abbattimento: -18°C"),
    ("seed-fenomeno-fermentazione-lattica.sql", "target", "pH sicuro fermentati: <4,6"),
    ("seed-fenomeno-trasferimento-calore.sql", "target", "pastorizzazione: 72°C×15s o 63°C×30min"),
    ("seed-principio-dvalue.sql", "scheda", "riduce la carica a livelli sicuri (riduzione 5–7 log)"),
    ("seed-principio-dvalue.sql", "scheda", "ridurre la carica batterica del 90%"),
    ("seed-sicurezza-atmosfera-modificata.sql", "scheda", "C. botulinum è anaerobio"),
    ("seed-sicurezza-atmosfera-modificata.sql", "causa", "pH >4,6 + Aw >0,93"),
    ("seed-sicurezza-zona-pericolo.sql", "scheda", "Tra 4°C e 60°C i batteri patogeni si moltiplicano"),
    ("seed-parametri-fisici.sql", "ph_note", "soglia sicurezza C.botulinum"),
    ("seed-parametri-fisici.sql", "t_sicurezza", "74°C interno"),
    ("seed-parametri-fisici.sql", "t_sicurezza", "63°C interno"),
    ("seed-parametri-fisici.sql", "variabilita", "essiccazione porta Aw <0.70"),
    # quarto giro (28/12): frase che segue una frase di sicurezza e ne è il seguito («Tra…»): finestra di una
    # frase. Era fra i non riconosciuti.
    ("seed-fenomeno-aw.sql", "scheda", "Tra 0,70 e 0,85 sopravvivono solo muffe e lieviti osmofili."),
]
# Valori legati alla sicurezza che la regola lessicale NON riconosce (scelta dichiarata): restano fuori dal
# blocco, ma con lo stato neutro e prudente, mai «orientativo».
NON_RICONOSCIUTI_SEED = [
    ("seed-fenomeno-aw.sql", "target", "<0,85 per shelf life estesa"),
]


def _oggetti_del_file(nome_file):
    testo = (RADICE / "grafo" / nome_file).read_text(encoding="utf-8")
    for m in re.finditer(r"'(\{.*?\})'", testo, re.S):
        try:
            d = json.loads(m.group(1).replace("''", "'"))
        except ValueError:
            continue
        if isinstance(d, dict):
            yield d


def _testo_campo(d, campo):
    v = d.get(campo)
    return v.get("it") if isinstance(v, dict) else v


def _contesto_come_la_chat(d):
    """L'oggetto del seed nel contesto come lo userebbe la chat (stessa forma di cerca_contesto)."""
    p = {k: d[k] for k in ai.CHIAVI_FISICHE if k in d}
    s = {k: _testo_campo(d, k) for k in ("scheda", "target", "ruolo", "causa")}
    s = {k: (v if isinstance(v, str) else "") for k, v in s.items()}
    return {"fenomeni": [{"name": "F", "domain": "d", "data": {"scheda": s["scheda"]},
                          "collegamenti": [{"verso": "P", "dominio": "d", "relazione": "si_manifesta_in", "id": "p",
                                            "tipo": "Prodotto", "data": {"target": s["target"], "ruolo": s["ruolo"]}}]}],
            "errori": [s["causa"]] if s["causa"] else [],
            "prodotti_fisici": [dict(p, nome="X")] if p else []}


def _trova(nome_file, campo, frammento):
    trovati = [d for d in _oggetti_del_file(nome_file) if frammento in str(_testo_campo(d, campo) or "")]
    assert trovati, (nome_file, campo, frammento)
    return trovati


def test_oracolo_del_seed_curato_a_mano():
    assert len(ORACOLO_SEED) >= 30
    assert len({(f, c, x) for f, c, x in ORACOLO_SEED}) == len(ORACOLO_SEED)


@pytest.mark.parametrize("nome_file,campo,frammento", ORACOLO_SEED)
def test_ogni_valore_di_sicurezza_noto_del_seed_e_nel_blocco(nome_file, campo, frammento):
    for d in _trova(nome_file, campo, frammento):
        u = _contesto_utente(_contesto_come_la_chat(d))
        assert TITOLO in u, (nome_file, frammento)
        resto, blocco = u.split(TITOLO, 1)
        assert frammento in blocco, (nome_file, frammento)
        assert frammento not in resto, (nome_file, frammento)


@pytest.mark.parametrize("nome_file,campo,frammento", NON_RICONOSCIUTI_SEED)
def test_i_valori_non_riconosciuti_del_seed_restano_non_verificati(nome_file, campo, frammento):
    for d in _trova(nome_file, campo, frammento):
        u = _contesto_utente(_contesto_come_la_chat(d))
        assert _etichetta(u, frammento) == NON_VERIFICATO, frammento
