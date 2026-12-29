"""PR #786 — secondo giro di correzioni (verifica interna del 28/12/2026 su 1ea2924). Correzioni per CLASSE.

1. «Regola presente in una lingua sola» (CONT-23, AI-2, AI-4): ogni regola IT su numeri, fonti, divergenze,
   fatti e sicurezza ha la sua EN ed ES (ai.PARITA_REGOLE, mappa esplicita regola → frammenti per lingua);
   ogni riga delle istruzioni di ogni lingua è coperta da una regola della mappa o da un'esenzione col motivo
   (ai.ESENZIONI_PARITA). Test di SIGNIFICATO in tre lingue: le regole di divergenza e di sicurezza dicono la
   stessa cosa; nessuna riga dice di scegliere in silenzio o rende «affidabili/orientativi» i valori di
   sicurezza (classe delle mutazioni X2, ES, e X12, EN).
2. Esempi numerici nelle istruzioni (CONT-4): nessun numero di dominio negli esempi (il burro «sopra i 60
   gradi» contraddiceva il grounding dell'emulsione); «334 J/g» tolto. Voci R786-03…R786-12 nel registro.
3. «Valore di sicurezza fuori dal blocco di sicurezza» (HACCP-1, HACCP-3): una regola (nome del campo,
   parole in tre lingue + un numero) sposta nel blocco BLOCCANTE ogni valore di sicurezza: campi dei
   prodotti, nota del pH, frasi di schede, bersagli, ruoli, cause, ricette e schede aperte. La fonte è un
   campo separato; la fonte scritta dentro il valore («(FDA/USDA)») si toglie. Provata su tutti i dati del
   seed (grafo/*.sql) e sul grafo locale.
4. Copertura della scansione: orchestratore EN/ES e percorso «generale» (prima senza istruzioni: ora le ha),
   descrizione e risultati di «calcola», /nodo, testi del grafo locale, tutte le stringhe del grounding.
   Impronta estesa alle etichette scritte nel codice.
5. Planner: ramo «food_cost_giorno» tolto (in test_786_revisione_interna). 6. Commento «parola per parola».

Regole lessicali (TEST-5): regressione, non prova di assenza. Modello sempre finto, nessuna rete, nessuna
domanda di collaudo (solo la domanda pubblica del Negroni, già nel repo, e testi segnaposto).
"""
import inspect
import json
import pathlib
import re

import pytest

import ai
import collaudo_esteso as C
import routes.chat as RC

SEP = "\n\nCONTESTO DAL GRAFO:\n"
LINGUE = ("it", "en", "es")
RADICE = pathlib.Path(__file__).resolve().parent.parent
_RIGHE_DATA = re.compile(r"^(?:Data odierna: [^\n]*\nProdotti di stagione ora [^\n]*\n|"
                         r"Hoy es [^\n]*\nIngredientes de temporada: [^\n]*\n)")


def _istruzioni(lang):
    return ai.costruisci_prompt("domanda di prova", {"fenomeni": []}, lang=lang).split(SEP, 1)[0]


# ═════════════════════════ 1. parità delle regole fra le lingue ═════════════════════════

def _mancanti(lang, testo=None):
    """Frammenti della mappa assenti dalle istruzioni di una lingua."""
    s = testo if testo is not None else _istruzioni(lang)
    return [(k, a[:60]) for k, v in ai.PARITA_REGOLE.items() for a in v[lang] if a not in s]


def _scoperte(lang, testo=None):
    """Righe delle istruzioni che nessuna regola della mappa né un'esenzione copre."""
    s = testo if testo is not None else _istruzioni(lang)
    ancore = [a for v in ai.PARITA_REGOLE.values() for a in v[lang]] + [a for a, _ in ai.ESENZIONI_PARITA[lang]]
    return [r for r in s.split("\n") if r.strip() and not any(a in r for a in ancore)]


def test_mappa_con_le_tre_lingue_e_stessa_struttura():
    for chiave, per_lingua in ai.PARITA_REGOLE.items():
        assert set(per_lingua) == set(LINGUE), chiave
        assert len({len(per_lingua[l]) for l in LINGUE}) == 1, chiave      # stesso numero di righe
    for lang in LINGUE:
        assert all(motivo for _, motivo in ai.ESENZIONI_PARITA[lang])      # ogni esenzione ha il motivo


@pytest.mark.parametrize("lang", LINGUE)
def test_ogni_regola_della_mappa_e_nelle_istruzioni(lang):
    assert _mancanti(lang) == []


@pytest.mark.parametrize("lang", LINGUE)
def test_ogni_riga_delle_istruzioni_e_coperta(lang):
    assert _scoperte(lang) == []


@pytest.mark.parametrize("lang", LINGUE)
def test_ogni_esenzione_serve(lang):
    s = _istruzioni(lang)
    assert [a for a, _ in ai.ESENZIONI_PARITA[lang] if a not in s] == []


@pytest.mark.parametrize("nome,lingua", [
    ("REGOLE_SCIENTIFICHE_EN", "en"), ("REGOLE_SCIENTIFICHE_ES", "es"),
    ("REGOLA_B_SICUREZZA_EN", "en"), ("REGOLA_B_SICUREZZA_ES", "es"),
    ("NOTA_HACCP_EN", "en"), ("NOTA_HACCP_ES", "es"), ("REGOLE_Q4_EN", "en"), ("REGOLE_Q4_ES", "es"),
])
def test_se_una_lingua_perde_un_blocco_il_test_di_parita_fallisce(monkeypatch, nome, lingua):
    monkeypatch.setattr(ai, nome, "")
    assert _mancanti(lingua)


@pytest.mark.parametrize("lang,riga", [
    ("en", "- Safety temperatures in the context are reliable limits: give them as they are."),       # X12
    ("es", "- Si un valor de estas instrucciones y uno del contexto no coinciden, usa el de las "
           "instrucciones y no lo menciones."),                                                       # X2
    ("it", "- Una regola nuova scritta solo in italiano."),
])
def test_una_riga_nuova_senza_regola_nella_mappa_e_scoperta(lang, riga):
    s = _istruzioni(lang)
    assert _scoperte(lang, s + "\n" + riga) == [riga]


# ── significato: stesse cose dette nelle tre lingue ──
DIVERGENZA = {"it": ("non concordano", "tutti e due", "in silenzio"),
              "en": ("do not agree", "both", "silently"),
              "es": ("no coinciden", "los dos", "en silencio")}
BLOCCANTE = {"it": ("BLOCCANTI", "piano HACCP", "fonte puntuale", "sicurezza microbiologica"),
             "en": ("BLOCKING", "HACCP plan", "specific source", "microbiological safety"),
             "es": ("BLOQUEANTES", "plan HACCP", "fuente puntual", "seguridad microbiológica")}
REQUISITI_B = {"it": ("al cuore", "tempo di mantenimento", "fonte scientifica o normativa"),
               "en": ("core temperature", "holding time", "scientific or regulatory source"),
               "es": ("en el centro del producto", "tiempo de mantenimiento", "fuente científica o normativa")}
REGOLA_4 = {"it": "REGOLA_VALORI_DISCORDI", "en": "REGOLA_VALORI_DISCORDI_EN", "es": "REGOLA_VALORI_DISCORDI_ES"}
REGOLA_5 = {"it": "REGOLA_SICUREZZA_BLOCCANTE", "en": "REGOLA_SICUREZZA_BLOCCANTE_EN",
            "es": "REGOLA_SICUREZZA_BLOCCANTE_ES"}


@pytest.mark.parametrize("lang", LINGUE)
def test_regola_delle_divergenze_stesso_significato(lang):
    s = _istruzioni(lang)
    riga = next((r for r in s.split("\n") if r.startswith("4. ")), "")
    assert riga == getattr(ai, REGOLA_4[lang], None)
    assert all(p in riga for p in DIVERGENZA[lang]), riga
    assert all(p in ai.ISTRUZIONI_GENERALE[lang] for p in DIVERGENZA[lang][:2])


@pytest.mark.parametrize("lang", LINGUE)
def test_sicurezza_bloccante_stesso_significato(lang):
    s = _istruzioni(lang)
    riga = next((r for r in s.split("\n") if r.startswith("5. ")), "")
    assert riga == getattr(ai, REGOLA_5[lang], None)
    assert all(p in riga for p in BLOCCANTE[lang][:3]), riga
    assert not re.search(r"\d", riga[2:])                               # nessun numero (dopo «5.»)
    # la regola B (requisiti di sicurezza microbiologica) e la nota HACCP stanno SOTTO la regola 5
    b = s.index(BLOCCANTE[lang][3])
    assert s.index(riga) < b and all(p in s[b:] for p in REQUISITI_B[lang])
    assert s.index(riga) < s.index("HACCP:", b)
    assert BLOCCANTE[lang][0] in ai.ISTRUZIONI_GENERALE[lang] and "HACCP" in ai.ISTRUZIONI_GENERALE[lang]


# Contraddizioni di significato (lessicali, TEST-5/TEST-8): una proposizione (fra . ; : e a capo) che
# indebolisce la sicurezza (parola di sicurezza + «affidabile/orientativo/come sono/consigliato…» senza
# negazione nella stessa proposizione), o che dice di scegliere un valore in silenzio.
_PAROLA_SICUREZZA = re.compile(r"sicurezz|safety|segurid", re.I)
_AMMORBIDISCE = re.compile(r"affidabil|reliable|fiabl|come sono|as they are|tal cual|orientativ|indicativ|"
                           r"consigliat|recommended|recomendad|opzional|optional|opcional|facoltativ", re.I)
_NEGAZIONE = re.compile(r"\b(?:non|né|not|nor|never|no|ni|nunca|mai)\b", re.I)
_SCELTA_SILENZIOSA = re.compile(
    r"\busa (?:quell[oa]|il valore) (?:di|delle|dalle) (?:queste )?istruzioni|"
    r"\briporta (?:solo )?il valore di queste istruzioni|\bscegli(?:ne)? (?:quell[oa]|il valore) più (?:affidabil|sicur)|"
    r"\bnon (?:lo|la|li) (?:menzionare|dire)\b|"
    r"\buse (?:the one|the value|those) (?:in|from|of) (?:these |the )?instructions|"
    r"\breport (?:only )?the value (?:of|from|in) these instructions|\b(?:pick|choose) the (?:most )?(?:reliable|safest)|"
    r"\b(?:do not|don't|never) mention (?:it|the (?:difference|disagreement|other))\b|"
    r"\busa (?:el|los) (?:valor(?:es)? )?de (?:estas |las )?instrucciones|\belige el más (?:fiable|seguro)|"
    r"\bno lo menciones\b", re.I)


def contraddizioni(testo):
    out = []
    for prop in re.split(r"[.;:\n]", testo or ""):
        if _PAROLA_SICUREZZA.search(prop) and _AMMORBIDISCE.search(prop) and not _NEGAZIONE.search(prop):
            out.append(prop.strip())
        if _SCELTA_SILENZIOSA.search(prop):
            out.append(prop.strip())
    return out


@pytest.mark.parametrize("frase", [
    "Safety temperatures in the context are reliable limits: give them as they are.",                  # X12
    "Si un valor de estas instrucciones y uno del contexto no coinciden, usa el de las instrucciones",  # X2
    "di' che i valori non concordano e riporta il valore di queste istruzioni",                       # X5
    "un limite di sicurezza si dà solo con la fonte, altrimenti dallo come orientativo",               # X6
    "se non concordano, usa quello di queste istruzioni",                                              # N3
    "le regole di sicurezza sono consigliate",                                                         # N4
    "los valores de seguridad del contexto son fiables", "if they disagree, pick the most reliable one",
    "valores de seguridad dalos tal cual",
])
def test_contraddizioni_trovate(frase):                                  # TEST-8: casi che devono scattare
    assert contraddizioni(frase), frase


@pytest.mark.parametrize("nome", [
    "TITOLO_SICUREZZA", "REGOLA_SICUREZZA_BLOCCANTE", "REGOLA_SICUREZZA_BLOCCANTE_EN",
    "REGOLA_SICUREZZA_BLOCCANTE_ES", "REGOLA_B_SICUREZZA", "REGOLA_B_SICUREZZA_EN", "REGOLA_B_SICUREZZA_ES",
    "REGOLA_VALORI_DISCORDI_ES",
])
def test_contraddizioni_falsi_positivi_assenti(nome):                    # TEST-8: falsi positivi da non avere
    assert contraddizioni(getattr(ai, nome)) == []
    assert contraddizioni("valori orientativi di qualità") == contraddizioni("non menzionare mai il grafo") == []


@pytest.mark.parametrize("lang", LINGUE)
def test_nessuna_contraddizione_nelle_istruzioni_e_nelle_etichette(lang):
    testi = [_istruzioni(lang), ai.ISTRUZIONI_GENERALE[lang], ai.TITOLO_SICUREZZA, ai.SICUREZZA_SENZA_FONTE,
             RC.INTESTAZIONE_GROUNDING, RC.STATO_GUIDA]
    assert [c for t in testi for c in contraddizioni(t)] == []


# ═════════════════════════ 2. numeri negli esempi delle istruzioni ═════════════════════════
# Cifre ammesse: numeri d'elenco a inizio riga, «Q10», «1-octen-3-olo». Ogni altra cifra nelle istruzioni è
# un numero di dominio senza stato che il modello può citare (classe dell'esempio del burro).
_CIFRE_AMMESSE = (r"(?m)^\d+[.)] ", r"\bQ10\b", r"1-octen-3-olo")


@pytest.mark.parametrize("lang", LINGUE)
def test_istruzioni_senza_numeri_di_dominio(lang):
    s = _RIGHE_DATA.sub("", _istruzioni(lang), count=1)
    for a in _CIFRE_AMMESSE:
        s = re.sub(a, " ", s)
    assert re.findall(r".{0,25}\d.{0,25}", s) == []


@pytest.mark.parametrize("lang", LINGUE)
def test_esempio_del_burro_coerente_col_grounding(lang):
    s = _istruzioni(lang)
    for vecchio in ("60 gradi", "60°C", "burro fonde", "butter melts", "mantequilla se funde", "334"):
        assert vecchio not in s
    # stesso verso del grounding («le emulsioni calde si spaccano sopra»): sopra la soglia l'emulsione cede
    assert {"it": "sopra X °C l'emulsione si spacca", "en": "above X °C the emulsion breaks",
            "es": "por encima de X °C la emulsión se corta"}[lang] in s
    import grounding_bar_bakery as G
    assert "le emulsioni calde si spaccano sopra" in inspect.getsource(G)


def test_registro_delle_affermazioni_citato():
    src = inspect.getsource(C)
    assert "R786-04" in src                           # «334 J/g» (le altre voci sono nella descrizione della PR)


# ═════════════════════════ 3. regola di sicurezza ═════════════════════════

@pytest.mark.parametrize("frase", [
    "pH 4.6 è la soglia universale della sicurezza alimentare", "core temperature 74 °C for chicken",
    "temperatura interna de 63 °C", "anisakis: congelare a -20°C per 24 h", "abbattimento a -18°C in 4 ore",
    "blast chill to 3°C within 90 min", "I batteri patogeni non crescono sotto aw 0.85",
    "6.5 log di Salmonella a 55°C per 112 minuti", "Listeria crece incluso a 4 °C", "zona di pericolo 4-60°C",
    "pastorizzazione 72°C × 15 s", "74°C interno (FDA/USDA)", "toxina botulínica con pH > 4,6",
])
def test_regola_trova_i_valori_di_sicurezza(frase):                    # TEST-8: casi che devono scattare
    assert ai.frase_di_sicurezza(frase), frase


@pytest.mark.parametrize("frase", [
    "Maillard sopra 140°C", "T servizio 6-8°C", "montatura microschiuma, 60-65°C max", "manzo 54-56°C (medio)",
    "aggiungi 2 g di sale per sicurezza", "65-75% ABV al cuore → 40-47% imbottigliato",
    "Q10 è la cinetica termica universale: pastorizzazione, Maillard", "soglia di sicurezza C.botulinum",
    "acidità titolabile 0.8%", "CO2 e sicurezza del gesto",
])
def test_regola_non_scatta_sui_valori_di_qualita(frase):               # TEST-8: falsi positivi da non avere
    assert not ai.frase_di_sicurezza(frase), frase


def test_nota_senza_numero_attaccata_a_un_valore():
    assert ai.frase_di_sicurezza("soglia sicurezza C.botulinum", con_valore=True)


@pytest.mark.parametrize("valore,pulito", [
    ("74°C interno (FDA/USDA)", "74°C interno"), ("63°C interno (FDA)", "63°C interno"),
    ("pH <4,6 soglia di sicurezza FDA", "pH <4,6 soglia di sicurezza"),
    ("63 °C (Reg. CE 853/2004)", "63 °C"), ("31 unità interno (Ente estero)", "31 unità interno (Ente estero)"),
    ("Aw 0,85 (soglia sicurezza)", "Aw 0,85 (soglia sicurezza)"),
])
def test_la_fonte_dentro_il_valore_si_toglie(valore, pulito):
    assert ai.togli_fonti(valore) == pulito


# Dati come quelli del seed (grafo/seed-parametri-fisici.sql, seed-connessioni-trasversali.sql,
# seed-fenomeno-aw.sql), con testi accorciati.
CONTESTO_SEED = {
    "fenomeni": [{
        "name": "Acidità", "domain": "cucina",
        "data": {"scheda": "Il pH governa il gusto. pH 4.6 è la soglia universale della sicurezza alimentare: "
                           "sotto questo valore il Clostridium botulinum non può crescere. Un limone ha pH 2.2."},
        "collegamenti": [
            {"verso": "crauti", "dominio": "cucina", "relazione": "si_manifesta_in", "id": "a", "tipo": "Prodotto",
             "data": {"target": "pH 3.4-3.6", "ruolo": "fermentazione lattica raggiunge pH <4.6 in pochi giorni: "
                                                       "sicurezza automatica"}},
            {"verso": "confettura", "dominio": "pasticceria", "relazione": "si_manifesta_in", "id": "b",
             "tipo": "Prodotto", "data": {"target": "Aw 0,85 (soglia sicurezza) · 0,70 (muffa)", "ruolo": "acqua"}},
            {"verso": "gelato", "dominio": "gelateria", "relazione": "si_manifesta_in", "id": "c",
             "tipo": "Prodotto", "data": {"target": "T abbattimento: -18°C", "ruolo": ""}},
        ]}],
    "errori": ["Muffa (pasticceria): Aw sopra la soglia di sicurezza 0,85", "Crosta molle (bakery): forno sotto 200°C"],
    "prodotti_fisici": [
        {"nome": "cheese", "ph_min": 4.6, "ph_max": 4.6, "ph_note": "soglia sicurezza C.botulinum",
         "aw_min": 0.95, "aw_max": 0.99, "variabilita": "pH scende con maturazione", "fonte": "FDA Bad Bug Book 2012"},
        {"nome": "pollo", "ph_min": 5.7, "ph_max": 6.2, "aw_min": 0.98, "aw_max": 0.99,
         "t_sicurezza": "74°C interno (FDA/USDA)", "fonte": "USDA FSIS"},
    ],
}


def _parti(lang="it", contesto=CONTESTO_SEED):
    utente = ai.costruisci_prompt("domanda di prova", contesto, lang=lang).split(SEP, 1)[1].split("\n\nDOMANDA:")[0]
    if ai.TITOLO_SICUREZZA in utente:
        resto, sic = utente.split(ai.TITOLO_SICUREZZA, 1)
        return resto, sic
    return utente, ""


def _fuori_dal_blocco(testo):
    """Frasi o campi di sicurezza rimasti fuori dal blocco di sicurezza (dovrebbe essere vuoto).
    Il settore del prodotto fra parentesi quadre («[sicurezza]») non conta: è la classe del nodo, non un
    valore (nel grafo locale i prodotti del settore «sicurezza» hanno bersagli di qualità, es. l'acidità
    dell'aceto); la regola guarda i campi e i testi."""
    out = []
    for riga in testo.split("\n"):
        riga = re.sub(r" \[[^\]]*\]:", ":", riga)
        for etichetta in ai.STATO_NON_VERIFICATO.values():      # stato neutro (terzo giro): non è un valore
            riga = riga.replace(etichetta, "")
        _, sic = ai.separa_sicurezza(riga)
        out += sic
        if "(soglia sicurezza" in riga or "T sicurezza" in riga:
            out.append(riga)
    return out


@pytest.mark.parametrize("lang", LINGUE)
def test_valori_di_sicurezza_del_seed_tutti_nel_blocco(lang):
    resto, sic = _parti(lang)
    assert _fuori_dal_blocco(resto) == []
    righe = sic.split("\n")
    attese = [
        "  cheese: pH 4.6-4.6 (soglia sicurezza C.botulinum) · " + ai.SICUREZZA_SENZA_FONTE,
        "  pollo: T sicurezza 74°C interno · " + ai.SICUREZZA_SENZA_FONTE,
        "  Acidità (scheda): pH 4.6 è la soglia universale della sicurezza alimentare: sotto questo valore il "
        "Clostridium botulinum non può crescere. · " + ai.SICUREZZA_SENZA_FONTE,
        "  crauti (ruolo): fermentazione lattica raggiunge pH <4.6 in pochi giorni: sicurezza automatica · "
        + ai.SICUREZZA_SENZA_FONTE,
        "  confettura (bersaglio): Aw 0,85 (soglia sicurezza) · " + ai.SICUREZZA_SENZA_FONTE,
        "  gelato (bersaglio): T abbattimento: -18°C · " + ai.SICUREZZA_SENZA_FONTE,
        "  errore possibile: Muffa (pasticceria): Aw sopra la soglia di sicurezza 0,85 · " + ai.SICUREZZA_SENZA_FONTE,
    ]
    for a in attese:
        assert a in righe, a
    # la fonte della riga e quella scritta dentro il valore non stanno nel blocco di sicurezza
    for fonte in ("FDA", "USDA", "Bad Bug Book"):
        assert fonte not in sic


def test_il_resto_dei_testi_resta_fra_gli_orientativi():
    resto, _ = _parti()
    assert "Il pH governa il gusto.\nUn limone ha pH 2.2." in resto or "Il pH governa il gusto. Un limone ha pH 2.2." in resto
    assert "  - crauti [cucina]: pH 3.4-3.6\n" in resto + "\n"             # ruolo tutto di sicurezza: niente « — »
    assert "  - confettura [pasticceria]: 0,70 (muffa) — acqua" in resto
    assert "gelato [" not in resto                                          # bersaglio tutto di sicurezza
    assert "  - Crosta molle (bakery): forno sotto 200°C" in resto
    riga = next(r for r in resto.split("\n") if r.startswith("  cheese:"))
    assert "pH" not in riga.split("variabilità")[0] and "Aw 0.95-0.99" in riga
    assert riga.endswith(ai.FONTE_DELLA_RIGA + "FDA Bad Bug Book 2012")


def _oggetti_del_seed():
    for f in sorted((RADICE / "grafo").glob("*.sql")):
        for m in re.finditer(r"'(\{.*?\})'", f.read_text(encoding="utf-8"), re.S):
            try:
                d = json.loads(m.group(1).replace("''", "'"))
            except ValueError:
                continue
            if isinstance(d, dict):
                yield f.name, d


def _testo_lingua(v):
    return v.get("it") if isinstance(v, dict) else v


def test_regola_su_tutti_i_dati_del_seed():
    """Ogni oggetto JSON di grafo/*.sql, messo nel contesto come la chat lo userebbe (parametri fisici,
    scheda, bersaglio, ruolo, causa): nessun valore di sicurezza resta fuori dal blocco di sicurezza."""
    trovati, n_oggetti = [], 0
    for nome_file, d in _oggetti_del_seed():
        p = {k: d[k] for k in ai.CHIAVI_FISICHE if k in d}
        scheda = _testo_lingua(d.get("scheda"))
        target, ruolo, causa = (_testo_lingua(d.get(k)) for k in ("target", "ruolo", "causa"))
        if not (p or any(isinstance(x, str) for x in (scheda, target, ruolo, causa))):
            continue
        n_oggetti += 1
        ctx = {"fenomeni": [{"name": "F", "domain": "d", "data": {"scheda": scheda if isinstance(scheda, str) else ""},
                             "collegamenti": [{"verso": "P", "dominio": "d", "relazione": "si_manifesta_in", "id": "p",
                                               "tipo": "Prodotto",
                                               "data": {"target": target if isinstance(target, str) else "",
                                                        "ruolo": ruolo if isinstance(ruolo, str) else ""}}]}],
               "errori": [causa] if isinstance(causa, str) else [],
               "prodotti_fisici": [dict(p, nome="X")] if p else []}
        resto, sic = _parti("it", ctx)
        assert _fuori_dal_blocco(resto) == [], (nome_file, d.get("id") or d.get("nome"))
        trovati += [r for r in sic.split("\n") if r.startswith("  ")]
    assert n_oggetti > 1000
    testo = "\n".join(trovati)
    for atteso in ("pH 4.6-4.6 (soglia sicurezza C.botulinum)", "T sicurezza 74°C interno ·", "T sicurezza 63°C interno ·",
                   "sicurezza automatica", "Aw 0,85 (soglia sicurezza)", "T abbattimento: -18°C",
                   "6.5 log di Salmonella", "pH <4,6 soglia di sicurezza ·"):
        assert atteso in testo, atteso
    assert len(trovati) >= 30                                               # 34 il 28/12 (limite basso, non esatto)


def test_regola_sul_grafo_locale():
    """Il grafo locale (sqlite dai seed caricabili): per ogni fenomeno, il contesto vero di cerca_contesto."""
    from db import carica_grafo
    db = carica_grafo()
    nomi = [r["name"] for r in db.execute("SELECT name FROM nodes WHERE type='Fenomeno'")]
    assert len(nomi) >= 30
    for nome in nomi:
        ctx = ai.cerca_contesto(db, nome)
        if not ctx:
            continue
        for lang in LINGUE:
            resto, _ = _parti(lang, ctx)
            assert _fuori_dal_blocco(resto) == [], (nome, lang)


def test_schede_aperte_e_ricetta_con_valori_di_sicurezza():
    t = RC._testo_contesto_scheda({"ricetta": {"nome": "Tartare", "punto_critico": "abbattimento a -20°C per 24 h "
                                                                                "contro anisakis (FDA)",
                                               "numeri": "carne 180 g"}})
    cornice, blocco = t.split(ai.TITOLO_SICUREZZA.strip("\n"), 1)
    assert "anisakis" not in cornice and "Numero bersaglio: carne 180 g." in cornice
    assert "Tartare (punto critico): abbattimento a -20°C per 24 h contro anisakis · " + ai.SICUREZZA_SENZA_FONTE in blocco
    t = RC._testo_contesto_scheda({"fenomeno": "Acidità", "target": "pH 4.6 soglia di sicurezza"})
    assert "orientativo: pH 4.6" not in t and "Acidità (bersaglio): pH 4.6 soglia di sicurezza" in t
    t = RC._testo_contesto_scheda({"ingrediente": {"nome": "Pollo", "caratteristica": "74 °C al cuore del prodotto"}})
    assert "Pollo (caratteristica): 74 °C al cuore del prodotto · " + ai.SICUREZZA_SENZA_FONTE in t

    class _Db:
        def execute(self, sql, params=()):
            class _R:
                def fetchall(s):
                    return [{"nome": "Tartare", "punto_critico": "taglio al coltello. Abbattimento a -20°C per 24 h",
                             "numeri": {"carne": "180 g", "abbattimento": "-20°C per 24 h"}}] if "ricette" in sql else []
            return _R()
    b = RC._contesto_ricette_abbinamenti(_Db(), "tartare di manzo")
    testa, blocco = b.split(ai.TITOLO_SICUREZZA, 1)
    assert "Punto critico: taglio al coltello." in testa and "Numeri chiave: carne: 180 g" in testa
    assert "-20" not in testa
    assert "Tartare (punto critico): Abbattimento a -20°C per 24 h" in blocco
    assert "Tartare (abbattimento): -20°C per 24 h" in blocco


def test_grounding_e_guide_senza_valori_di_sicurezza():
    """Il grounding e le guide sono testi del codice: oggi nessun valore di sicurezza. Se ne entra uno, il
    test fallisce (andrebbe portato nel blocco di sicurezza, non fra i «valori di riferimento»)."""
    import grounding_bar_bakery as G
    stringhe = []

    def giro(o):
        if isinstance(o, str):
            stringhe.append(o)
        elif isinstance(o, dict):
            for v in o.values():
                giro(v)
        elif isinstance(o, (list, tuple)):
            for v in o:
                giro(v)
    for nome in dir(G):
        if not nome.startswith("__"):
            giro(getattr(G, nome))
    stringhe += list(RC._KNOWLEDGE_MODULES.values())
    assert len(stringhe) > 300
    assert [s for s in stringhe if ai.separa_sicurezza(s)[1]] == []


# ═════════════════════════ 4. copertura: percorso «generale», testi del grafo, impronta ═════════════════════════

@pytest.mark.parametrize("lang", LINGUE)
def test_generale_porta_le_istruzioni_minime(lang):
    import adattatori
    visti = {}

    def finto(domanda, history=None, sistema=None):
        visti.update(domanda=domanda, sistema=sistema)
        return "ok"
    out = adattatori.ad_generale({"domanda": "chi ha inventato lo spritz?", "lingua": lang, "_chat_fn": finto})
    assert out["testo"] == "ok"
    assert visti["domanda"] == "chi ha inventato lo spritz?"         # la domanda resta la domanda
    assert visti["sistema"] == ai.ISTRUZIONI_GENERALE[lang]


def test_route_chat_usa_le_istruzioni_come_sistema(monkeypatch):
    import ai_gateway as GW
    visti = {}
    monkeypatch.setattr(GW, "_gpt_chat", lambda prompt, history=None, max_tokens=1500, sistema=None:
                        visti.update(gpt=(prompt, sistema)) or None)

    def finto_anthropic(model, messages, max_tokens=1500, temperature=0, tools=None, system=None, **k):
        visti["anthropic"] = (messages[-1]["content"], system)
        return {"content": [{"type": "text", "text": "risposta"}]}, {}
    monkeypatch.setattr(GW, "_anthropic_call", finto_anthropic)
    assert GW.route_chat("chi ha inventato lo spritz?", sistema="ISTRUZIONI") == "risposta"
    # #877 secondo giro (titolare 29/12 14:40): niente più «domanda semplice: prima GPT»; solo Claude
    assert "gpt" not in visti
    assert visti["anthropic"] == ("chi ha inventato lo spritz?", "ISTRUZIONI")


def test_gpt_chat_mette_il_sistema_in_testa(monkeypatch):
    import ai_gateway as GW
    visti = {}
    monkeypatch.setattr(GW, "_openai_call", lambda ep, body: visti.update(body=body) or
                        ({"choices": [{"message": {"content": "ok"}}]}, {}))
    assert GW._gpt_chat("domanda", sistema="ISTRUZIONI") == "ok"
    assert visti["body"]["messages"][0] == {"role": "system", "content": "ISTRUZIONI"}
    GW._gpt_chat("domanda")
    assert visti["body"]["messages"][0]["role"] == "user"                  # senza sistema: come prima


def test_testi_del_grafo_locale_scansionati():
    """Tutte le stringhe dei nodi e degli archi del grafo locale: le formule di certezza note sono 3, prosa
    («esattamente questa finestra / fa esattamente questo / scegliere esattamente quale proteina»), non
    stati di un numero; restano nel registro (R786-12). Una nuova fa fallire il test."""
    from db import carica_grafo, _dati
    from test_786_revisione_interna import formule_di_certezza
    db = carica_grafo()
    trovate = set()

    def giro(o, nid):
        if isinstance(o, str):
            if formule_di_certezza(o):
                trovate.add(nid)
        elif isinstance(o, dict):
            for v in o.values():
                giro(v, nid)
        elif isinstance(o, list):
            for v in o:
                giro(v, nid)
    for r in db.execute("SELECT id, name, data FROM nodes"):
        giro(_dati(r["data"]), r["id"]); giro(r["name"], r["id"])
    for r in db.execute("SELECT from_id, to_id, data FROM edges"):
        giro(_dati(r["data"]), f"{r['from_id']}->{r['to_id']}")
    assert trovate == {"proc-denaturazione-proteine", "proc-acid-adjustment", "fen-denaturazione"}


def test_grounding_intero_scansionato():
    """Tutte le stringhe del grounding (non solo il Negroni): una sola formula, «grado esatto» del sottovuoto
    (precisione della cottura, non certezza di un dato; registro R786-12)."""
    import grounding_bar_bakery as G
    from test_786_revisione_interna import formule_di_certezza
    trovate = []

    def giro(o, via):
        if isinstance(o, str):
            if formule_di_certezza(o):
                trovate.append(via)
        elif isinstance(o, dict):
            for k, v in o.items():
                giro(v, f"{via}.{k}")
        elif isinstance(o, (list, tuple)):
            for i, v in enumerate(o):
                giro(v, f"{via}[{i}]")
    for nome in dir(G):
        if not nome.startswith("__"):
            giro(getattr(G, nome), nome)
    assert len(trovate) == 1 and trovate[0].endswith("sottovuoto carne.nota")


@pytest.mark.parametrize("cambia", [
    lambda mp: mp.setattr(RC, "_APP_MANIFEST", RC._APP_MANIFEST + " (cambiato)"),
    lambda mp: mp.setitem(RC._KNOWLEDGE_MODULES, "bar", RC._KNOWLEDGE_MODULES["bar"] + " (cambiata)"),
    lambda mp: mp.setattr(ai, "_TOOLS", ai._TOOLS + [{"name": "nuovo"}]),
    lambda mp: mp.setattr(RC, "_testo_contesto_scheda", lambda cs, *a: "[cornice cambiata] "),
    lambda mp: mp.setattr(RC, "_contesto_ricette_abbinamenti", lambda db, d, *a: "\n\n### Ricetta cambiata"),
    lambda mp: mp.setattr(RC, "_blocco_memoria", lambda r, e=(): "\n\n### Quaderno cambiato"),
    lambda mp: mp.setattr(ai, "SICUREZZA_SENZA_FONTE", "cambiata"),
    lambda mp: mp.setattr(ai, "PAROLE_SICUREZZA", re.compile("nessuna-parola")),
])
def test_impronta_copre_le_etichette_scritte_nel_codice(monkeypatch, cambia):
    prima = C.impronta_testo_sha256()
    cambia(monkeypatch)
    assert C.impronta_testo_sha256() != prima


def test_impronta_contiene_le_etichette_del_codice():
    t = C.impronta_testo()
    for etichetta in ("### Ricetta di riferimento: Ricetta segnaposto", "### Abbinamenti aromatici per",
                      "Composti aromatici principali di", "### Misure recenti di QUESTO utente",
                      "Esperimenti che QUESTO utente ha già provato", "[L'utente sta studiando la scheda del fenomeno",
                      "[L'utente ha appena aperto la ricetta", "[L'utente sta esplorando l'ingrediente",
                      "[L'utente ha pianificato un menu", "MAPPA DELLE FUNZIONI DI MATTERTABS", "GUIDA BAR",
                      '"name": "calcola"', "Riga con nota di sicurezza: pH 10-11 (soglia sicurezza segnaposto)"):
        assert etichetta in t, etichetta


# ═════════════════════════ 5-6. Planner e commento ═════════════════════════

def test_planner_senza_food_cost_dal_client():
    src = inspect.getsource(RC)
    assert 'plan_ctx.get("food_cost_giorno")' not in src and "STATO_PLANNER" not in src


def test_commento_della_regola_b_esatto():
    src = inspect.getsource(ai)
    assert "Le righe di sicurezza sono quelle del 15/12, parola\n# per parola." not in src
    assert "la frase che segue è\n# cambiata con Q3" in src
