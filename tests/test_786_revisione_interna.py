"""PR #786 — correzioni della revisione interna del 28/12/2026 (su 2754101).

1. Regole 4 e 5 (pH della pasta madre, latte del cappuccino) tolte dalle istruzioni e messe nel registro
   delle affermazioni da verificare (R786-01/02); via «INVIOLABILI»; sicurezza alimentare BLOCCANTE senza
   numeri; se istruzioni e valori ricevuti non concordano si dichiara, non se ne scarta uno (CONT-4, AI-2).
2. Manifest: niente «454 ricette certificate» (CONT-25).
3. Food cost del Planner: calcolato da Matter, non «dato suo» (AI-3, CONT-2).
4. Valori di sicurezza in un blocco proprio, bloccante, con fonte per singolo valore; la fonte del
   prodotto non li copre (HACCP-1, HACCP-3).
5. Le sei mutazioni sopravvissute (Quaderno, Planner, «EXACTAMENTE» ES, «EXACTLY… verified» EN,
   «Dati verificati» nella scheda ingrediente, nota che diventa fonte «verificato») e una scansione di
   tutti i testi di prompt IT/EN/ES costruiti dai percorsi della chat (formule di certezza in tre lingue).
6. Stato «verificato»: oggi nessun dato lo ha (vedi ai.py); nessun blocco lo dichiara.
7. Impronta del collaudo esteso: comprende anche le etichette dei blocchi.

Modello sempre finto, nessuna chiamata di rete. Nessuna domanda di collaudo: le rotte usano solo la
domanda pubblica già nel repo (Negroni, Q1 del 12/12). I numeri dei dati finti sono segnaposto.
La scansione è una regressione sul testo (TEST-5): non prova che il modello rispetterà gli stati e non
guarda i testi che arrivano dal database (schede, ricette, abbinamenti reali).
"""
import hashlib
import inspect
import json
import re

import pytest

import ai
import ai_gateway as GW
import collaudo_esteso as C
import routes.chat as RC

SEP = "\n\nCONTESTO DAL GRAFO:\n"
DOMANDA_ROTTE = "Il mio Negroni mescolato è troppo acquoso, perché?"   # già in test_q3q4_intestazione_grounding
LINGUE = ("it", "en", "es")


# ───────────────────────── scanner delle formule di certezza ─────────────────────────
# Parole vietate in tre lingue (case-insensitive). «esatt…/exact…» coprono anche «numeri esatti»,
# «exact target numbers», «números exactos».
CERTEZZA = re.compile(
    r"esatt\w*|exact\w*|"                                   # esattamente / exactly / exactamente
    r"verificat\w*|verified|verificad\w*|"                  # verificato / verified / verificado
    r"inviolabil\w*|inviolable\w*|"                         # inviolabili / inviolable
    r"certificat\w*|certified|certificad\w*|"               # certificata / certified / certificada
    r"negoziabil\w*|negotiable|negociabl\w*",               # (non) negoziabili / negotiable / negociable
    re.IGNORECASE)
# Usi ammessi, ognuno col suo motivo. Si tolgono dal testo prima della scansione (maiuscole comprese).
AMMESSI = (
    r"\bnon verificat\w*", r"\bnot verified\b", r"\bno verificad\w*",   # negazione: è lo stato «non verificato»
    r"né come verificati",                   # STATO_GUIDA: «non presentarli come regola né come verificati»
    r"senza fonte verificata",               # guida bar: «senza fonte verificata: non presentarli come regola»
    r"non è per questo «verificato»", r"is not «verified» for that reason", r"no está\s+«verificado» por eso",
                                             # regola 9: un numero del contesto non è per questo verificato
    r"«dati verificati»", r"«verified data»", r"«datos verificados»",   # Q4: parole che la chat NON deve scrivere
    r"va verificata con il piano HACCP",     # regola B: rimando al piano HACCP, non un'attestazione
    r"esattamente questa nota", r"exactly this note", r"exactamente esta nota",
                                             # nota HACCP da copiare parola per parola (testo di sicurezza approvato)
    # negazioni nei testi del calcolatore («calcola»): dicono che la fonte NON è verificata
    r"\b(?:no|with no|without)\s+verified source", r"don't have a verified source", r"sin fuente verificada",
    r"aún no tienen una fuente verificada", r"non hanno ancora una fonte verificata",
    # calcolatore: istruzioni di pesata e di ripetizione all'utente, non certezza di un dato
    r"(?i)pesa la farina esatta", r"(?i)weigh the flour exactly", r"(?i)pesa la harina exacta", r"repeat exactly",
    r"is exact\b", r"es exacta\b", r"è esatt[oa]\b",       # «la cuenta (costo/precio×100) es exacta»: aritmetica
    r"per dare risultati esatti", r"for exact results", r"un calcolo esatto",   # risultato del calcolatore
                                             # sui numeri dell'utente ([CALCOLO]), non un dato dichiarato certo
    # «verificato» accompagnato dalla fonte (stato V, oggi non usato: vedi ai.py)
    r"\bverificat\w* su fonte: \S+", r"\bverified against: \S+", r"\bverificad\w* con fuente: \S+",
)


def formule_di_certezza(testo):
    t = testo
    for a in AMMESSI:
        t = re.sub(a, " ", t)
    return [m.group(0) for m in CERTEZZA.finditer(t)]


@pytest.mark.parametrize("frase", [
    "usa ESATTAMENTE questi", "Use EXACTLY the verified target numbers", "usa EXACTAMENTE los números",
    "Dati verificati", "fonte: verificato", "valori verificati", "parametros verificados",
    "REGOLE SCIENTIFICHE INVIOLABILI", "reglas inviolables", "454 ricette certificate", "certified recipes",
    "receta certificada", "sono corretti e NON negoziabili", "non-negotiable", "no negociables",
    "i numeri-bersaglio esatti", "exact target numbers", "números exactos",
])
def test_scanner_trova_le_formule_di_certezza(frase):            # TEST-8: casi che devono scattare
    assert formule_di_certezza(frase), frase


@pytest.mark.parametrize("frase", [
    "orientativi, fonte non indicata (non verificati)", "reference value, not verified", "no verificado",
    "non presentarli come regola né come verificati.", "«dati verificati»", "verificato su fonte: Ente X",
    "esattamente questa nota:", "va verificata con il piano HACCP", "usa il tool 'calcola' per dare risultati esatti",
])
def test_scanner_non_scatta_sugli_usi_ammessi(frase):            # TEST-8: falsi positivi da non avere
    assert formule_di_certezza(frase) == [], frase


# ───────────────────────── dati finti ─────────────────────────

CONTESTO_COMPLETO = {
    "fenomeni": [{
        "name": "Fenomeno di prova", "domain": "cucina",
        "data": {"scheda": "Scheda di prova con un valore 11-12 unità."},
        "collegamenti": [{"verso": "Prodotto di prova", "dominio": "cucina", "relazione": "si_manifesta_in",
                          "id": "p1", "tipo": "Prodotto", "data": {"target": "13 unità", "ruolo": "prova"}}],
    }],
    "errori": ["Errore di prova (cucina): sopra 14 unità cede"],
    "prodotti_fisici": [
        {"nome": "Ingrediente con fonte", "ph_min": 1.5, "ph_max": 1.6, "fonte": "Ente di prova"},
        {"nome": "Ingrediente senza fonte", "brix": 17},
        {"nome": "Ingrediente con note", "brix": 18, "note": "nota di prova"},
        # come il pollo del seed: pH, Aw, temperatura di sicurezza e una fonte unica per la riga
        {"nome": "Prodotto di sicurezza", "ph_min": 2.1, "ph_max": 2.2, "aw_min": 0.5, "aw_max": 0.6,
         "t_sicurezza": "31 unità interno (Ente estero)", "fonte": "Ente della riga"},
        {"nome": "Prodotto di sicurezza con fonte", "t_sicurezza": "32 unità", "t_sicurezza_fonte": "Norma di prova"},
    ],
}


class _Righe:
    def __init__(self, righe):
        self._r = righe

    def fetchall(self):
        return self._r


class _DbFinto:
    def execute(self, sql, params=()):
        if "FROM ricette" in sql:
            return _Righe([{"nome": "Ricetta di prova", "punto_critico": "punto di prova a 21 unità",
                            "numeri": {"campo_a": "22 unità"}}])
        return _Righe([])


class _CursoreFinto:
    def __init__(self):
        self._ultima = ""

    def execute(self, sql, params=()):
        self._ultima = sql

    def fetchall(self):
        return [("fenomeno di prova", 23, "unità", "")] if "misure_salvate" in self._ultima else []

    def close(self):
        pass


class _ConnFinta:
    def cursor(self):
        return _CursoreFinto()


def _quaderno(monkeypatch):
    monkeypatch.setattr(RC, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(RC, "_get_conn", lambda: _ConnFinta())
    monkeypatch.setattr(RC, "_release_conn", lambda c: None)
    return RC._contesto_memoria_utente("00000000-0000-4000-8000-000000000000")


@pytest.fixture
def app_client(monkeypatch):
    monkeypatch.delenv("ADMIN_SECRET", raising=False)
    monkeypatch.setattr(ai, "_haiku_raw", lambda prompt, max_tokens=600: "")   # estrazione termini: nessuna rete
    import app as A
    return A.app.test_client()


def _azzera_limitatori(monkeypatch):
    # la scansione fa 24 richieste di fila: i limitatori in memoria si azzerano a ogni richiesta
    import utils
    for nome in ("_rate_store", "_rate_store_ai"):
        if hasattr(utils, nome):
            monkeypatch.setattr(utils, nome, {})


def _prompt_chiedi(app_client, monkeypatch, lang="it", **extra):
    _azzera_limitatori(monkeypatch)
    visti = []

    def finto_modello(prompt, history=None, **k):
        visti.append(prompt)
        return "risposta di prova"
    monkeypatch.setattr(RC, "chiedi_mistral", finto_modello)
    r = app_client.post("/chiedi", json={"domanda": DOMANDA_ROTTE, "lang": lang, **extra})
    assert r.status_code == 200, r.data[:300]
    assert len(visti) == 1
    return visti[0]


def _prompt_stream(app_client, monkeypatch, lang="it"):
    _azzera_limitatori(monkeypatch)
    visti = []

    def finto_stream(model, messages, **k):
        visti.append((k.get("system") or "") + "\n\n" + messages[-1]["content"])
        yield {"tipo": "testo", "delta": "risposta di prova"}
        yield {"tipo": "stop", "stop_reason": "end_turn"}
    monkeypatch.setattr(GW, "_anthropic_stream", finto_stream)
    r = app_client.post(f"/chiedi/stream?lang={lang}", json={"domanda": DOMANDA_ROTTE})
    assert r.status_code == 200
    r.get_data()
    assert len(visti) == 1
    return visti[0]


SCHEDE = {
    "fenomeno": {"fenomeno": "Fenomeno di prova", "target": "24 unità"},
    "ricetta": {"ricetta": {"nome": "Ricetta di prova", "numeri": "25 unità"}},
    "ingrediente": {"ingrediente": {"nome": "Ingrediente di prova", "caratteristica": "valore 26 unità"}},
    "planner": {"planner": {"ricette": ["Piatto di prova"], "food_cost_giorno": 27}},
}

# Un esempio per calcolo (numeri segnaposto plausibili), per la scansione dei testi di «calcola».
CALCOLI_PROVA = (
    ("diluizione", {"ingredienti": [{"nome": "gin", "vol_ml": 30, "abv_perc": 40}], "dil_perc": 20}),
    ("bilanciamento_sour", {"spirit_vol": 45, "spirit_abv": 40, "agrume_vol": 25, "agrume_acid_perc": 6,
                            "sciroppo_vol": 20, "sciroppo_brix": 50}),
    ("idratazione_pane", {"farina_g": 1000, "acqua_g": 650}),
    ("q10_fermentazione", {"tempo_base_h": 8, "temp_ref_c": 24, "temp_reale_c": 20}),
    ("estrazione_caffe", {"dose_g": 18, "bevanda_g": 36, "tds_perc": 9}),
    ("pareggia_acidita", {"vol_ml": 1000, "acido_cur_perc": 0.5, "acido_tgt_perc": 6}),
    ("scalatore_impasto", {"peso_totale_g": 1000, "percentuali": {"farina": 100, "acqua": 65, "sale": 2}}),
    ("conversione_teglie", {"base1_cm": 30, "alt1_cm": 40, "base2_cm": 20, "alt2_cm": 30}),
    ("food_cost_piatto", {"ingredienti": [{"nome": "x", "grammi": 100, "prezzo_kg": 10}], "prezzo_vendita": 10}),
    ("temperatura_servizio_vino", {"tipo_vino": "rosso", "temp_attuale_c": 20}),
    ("brix_to_abv", {"brix": 22}),
    ("resa_calo_peso", {"peso_crudo_g": 1000, "costo_kg": 10, "calo_perc": 25}),
)


def _prompt_nodo(app_client, monkeypatch, lang):
    """Prompt che /nodo costruisce per un nodo vero del grafo locale (risposta non in cache)."""
    _azzera_limitatori(monkeypatch)
    visti = []
    monkeypatch.setattr(RC, "chiedi_mistral", lambda prompt, *a, **k: visti.append(prompt) or "risposta di prova")
    r = app_client.post(f"/nodo?lang={lang}", json={"id": "fen-acidita"})
    assert r.status_code == 200, r.data[:300]
    assert len(visti) == 1
    return visti[0]


def _tutti_i_testi(app_client, monkeypatch):
    """Ogni testo di prompt IT/EN/ES che i percorsi della chat costruiscono, coi dati finti sopra."""
    t = {}
    for lang in LINGUE:
        t[f"costruisci_prompt {lang}"] = ai.costruisci_prompt("domanda di prova", CONTESTO_COMPLETO, lang=lang)
        t[f"/chiedi {lang}"] = _prompt_chiedi(app_client, monkeypatch, lang=lang)
        t[f"/chiedi/stream {lang}"] = _prompt_stream(app_client, monkeypatch, lang=lang)
        for nome, scheda in SCHEDE.items():
            t[f"/chiedi {lang} scheda {nome}"] = _prompt_chiedi(app_client, monkeypatch, lang=lang, contesto=scheda)
    t["ricetta e abbinamenti"] = RC._contesto_ricette_abbinamenti(_DbFinto(), "ricetta prova")
    t["Quaderno"] = _quaderno(monkeypatch)
    for dominio in ("bar", "pasticceria", "cucina", "caffetteria", "panificazione"):
        t[f"guida {dominio}"] = RC._contesto_knowledge_module("Perché succede nell'impasto?",
                                                              {"fenomeni": [{"domain": dominio}]})
    t["manifest"] = RC._contesto_manifest("quali strumenti ci sono")
    t["intestazione grounding"] = RC.INTESTAZIONE_GROUNDING
    import adattatori
    from db import carica_grafo
    for lang in LINGUE:                       # secondo giro: orchestratore anche EN/ES, e il «generale»
        t[f"orchestratore {lang}"] = adattatori.assembla_contesto_scienza(carica_grafo(), DOMANDA_ROTTE, lang, "")["prompt"]
        visti = {}
        adattatori.ad_generale({"domanda": DOMANDA_ROTTE, "lingua": lang,
                                "_chat_fn": lambda d, history=None, sistema=None: visti.update(s=sistema) or "ok"})
        t[f"generale {lang}"] = visti["s"]
        t[f"/nodo {lang}"] = _prompt_nodo(app_client, monkeypatch, lang)
    t["strumenti (_TOOLS)"] = json.dumps(ai._TOOLS, ensure_ascii=False)
    import motore
    for lang in LINGUE:
        t[f"calcola {lang}"] = json.dumps([motore.esegui(n, dict(pr), lang=lang) for n, pr in CALCOLI_PROVA],
                                          ensure_ascii=False)
    p = C.prepara(carica_grafo(), DOMANDA_ROTTE, "candidata", lambda d: [])
    t["collaudo esteso"] = p["sistema"] + "\n\n" + p["messaggio"]
    t["impronta"] = C.impronta_testo()
    return t


# ───────────────────────── 5. scansione generale ─────────────────────────

def test_nessun_testo_di_prompt_contiene_formule_di_certezza(app_client, monkeypatch):
    testi = _tutti_i_testi(app_client, monkeypatch)
    assert all(testi.values()) and len(testi) == 3 * 7 + 11 + 3 * 3 + 1 + 3
    trovate = {k: formule_di_certezza(v) for k, v in testi.items()}
    assert {k: v for k, v in trovate.items() if v} == {}


# ───────────────────────── 5. le sei mutazioni sopravvissute ─────────────────────────
# Ognuna è applicata qui sul codice e la scansione deve trovarla (M3, M5, M7, M8, V7, V2c).

def test_m3_quaderno_con_esattamente_viene_trovata(monkeypatch):
    monkeypatch.setattr(RC, "STATO_MEMORIA", RC.STATO_MEMORIA + " — usa ESATTAMENTE questi valori")
    assert formule_di_certezza(_quaderno(monkeypatch)) == ["ESATTAMENTE"]


def test_m3_quaderno_pulito(monkeypatch):
    b = _quaderno(monkeypatch)
    assert "fenomeno di prova: 23unità" in b and formule_di_certezza(b) == []


def test_m5_planner_con_esattamente_viene_trovato(app_client, monkeypatch):
    # M5 colpiva STATO_PLANNER, tolto col ramo del food cost (28/12): la stessa mutazione sulla cornice
    # che resta (elenco dei piatti) viene trovata dalla scansione.
    orig = RC._testo_contesto_scheda
    monkeypatch.setattr(RC, "_testo_contesto_scheda", lambda cs, *a: orig(cs, *a).replace("Rispondi su QUESTO menu",
                                                                                   "Usa ESATTAMENTE questo menu"))
    p = _prompt_chiedi(app_client, monkeypatch, contesto=SCHEDE["planner"])
    assert "ESATTAMENTE" in formule_di_certezza(p)


@pytest.mark.parametrize("lang,prima,dopo", [
    ("es", "- Usa los números del contexto cuando estén disponibles",
     "- Usa EXACTAMENTE los números del contexto cuando estén disponibles"),            # M7
    ("en", "- Use the target numbers from the context when available",
     "- Use EXACTLY the verified target numbers from the context when available"),     # M8
])
def test_m7_m8_istruzioni_es_en_vengono_trovate(lang, prima, dopo):
    p = ai.costruisci_prompt("domanda di prova", CONTESTO_COMPLETO, lang=lang)
    assert p.count(prima) == 1 and formule_di_certezza(p) == []
    mutato = p.replace(prima, dopo)
    assert formule_di_certezza(mutato)


def test_v7_scheda_ingrediente_con_dati_verificati_viene_trovata(app_client, monkeypatch):
    monkeypatch.setattr(RC, "STATO_SCHEDA_INGREDIENTE", "Dati verificati")
    p = _prompt_chiedi(app_client, monkeypatch, contesto=SCHEDE["ingrediente"])
    assert formule_di_certezza(p) == ["verificati"]


def test_v2c_una_nota_non_diventa_fonte():
    _, utente = ai.costruisci_prompt("domanda di prova", CONTESTO_COMPLETO, lang="it").split(SEP, 1)
    riga = next(r for r in utente.split("\n") if "Ingrediente con note" in r)
    assert "note: nota di prova" in riga
    assert riga.endswith(ai.con_stato(ai.FONTE_NON_INDICATA)) and "fonte indicata" not in riga
    assert formule_di_certezza(riga) == []


def test_v2c_mutazione_nota_come_fonte_verificata_viene_trovata(monkeypatch):
    monkeypatch.setattr(ai, "FONTE_NON_INDICATA", " · fonte: verificato")
    p = ai.costruisci_prompt("domanda di prova", CONTESTO_COMPLETO, lang="it")
    assert "verificato" in formule_di_certezza(p)


# ───────────────────────── 1. regole 4 e 5, INVIOLABILI, divergenze, sicurezza bloccante ─────────────────────────

@pytest.mark.parametrize("lang", LINGUE)
def test_regole_4_e_5_tolte_in_ogni_lingua(lang):
    p = ai.costruisci_prompt("domanda di prova", {"fenomeni": []}, lang=lang)
    for testo in ("Pasta madre: pH", "4.2-4.5", "3.8-4.2", "Latte per cappuccino", "65-68°C", "60-65°C"):
        assert testo not in p, (lang, testo)


def test_titolo_senza_inviolabili():
    sistema = ai.costruisci_prompt("domanda di prova", {"fenomeni": []}, lang="it").split(SEP, 1)[0]
    assert "INVIOLABIL" not in sistema.upper()
    assert sistema.count(ai.REGOLE_SCIENTIFICHE_TITOLO + "\n1. Il glutine") == 1


def test_divergenza_fra_istruzioni_e_valori_si_dichiara():
    sistema = ai.costruisci_prompt("domanda di prova", {"fenomeni": []}, lang="it").split(SEP, 1)[0]
    riga = next(r for r in sistema.split("\n") if r.startswith("4. "))
    assert riga == ai.REGOLA_VALORI_DISCORDI
    assert "queste istruzioni" in riga and "valori di riferimento" in riga
    assert "i valori non concordano" in riga and "non scartarne uno" in riga and "in silenzio" in riga


def test_sicurezza_bloccante_senza_numeri():
    sistema = ai.costruisci_prompt("domanda di prova", {"fenomeni": []}, lang="it").split(SEP, 1)[0]
    riga = next(r for r in sistema.split("\n") if r.startswith("5. "))
    assert riga == ai.REGOLA_SICUREZZA_BLOCCANTE
    assert "BLOCCANTI" in riga and "piano HACCP" in riga and "fonte puntuale" in riga
    assert not re.search(r"\d", riga[2:]), riga                     # nessun numero (dopo «5.»)
    # la regola B e la nota HACCP restano subito sotto, invariate
    assert sistema.index(riga) < sistema.index(ai.REGOLA_B_SICUREZZA.split("\n")[0])
    assert "HACCP: questo è un principio generale" in sistema


def test_registro_affermazioni_da_verificare_citato():
    src = inspect.getsource(ai.costruisci_prompt)
    assert "R786-01" in src and "R786-02" in src


# ───────────────────────── 2. manifest ─────────────────────────

def test_manifest_senza_certificate_e_senza_conteggio_fisso_delle_ricette():
    m = RC._contesto_manifest("quali strumenti ci sono")
    assert RC.MANIFEST_RICETTE in m
    assert "certificat" not in m.lower()
    assert not re.search(r"\d[\d.]*\s+ricette", m), m
    riga = next(r for r in m.split("\n") if r.startswith("• RICETTE"))
    assert "non verificate" in riga


# ───────────────────────── 3. Planner ─────────────────────────
# Secondo giro (28/12): il ramo «food_cost_giorno» è tolto (nessuna pagina lo manda; il valore sarebbe
# arrivato dal client). Un food cost mandato dal client non entra nel prompt; i piatti sì.

def test_food_cost_del_planner_dal_client_ignorato(app_client, monkeypatch):
    p = _prompt_chiedi(app_client, monkeypatch, contesto=SCHEDE["planner"])
    assert "menu di 1 piatti nel Planner: Piatto di prova." in p
    assert "27" not in p.split("DOMANDA:", 1)[1] and "Food cost medio" not in p and "dato suo" not in p
    assert not hasattr(RC, "STATO_PLANNER")


# ───────────────────────── 4. valori di sicurezza ─────────────────────────

def _blocchi():
    _, utente = ai.costruisci_prompt("domanda di prova", CONTESTO_COMPLETO, lang="it").split(SEP, 1)
    fisici = utente.split(ai.con_stato(ai.STATO_NUMERI_FISICI), 1)[1].split(ai.TITOLO_SICUREZZA, 1)[0]
    sicurezza = utente.split(ai.TITOLO_SICUREZZA, 1)[1].split("\n\nDOMANDA:", 1)[0]
    return fisici, sicurezza


def test_sicurezza_fuori_dai_valori_orientativi():
    fisici, sicurezza = _blocchi()
    assert "T sicurezza" not in fisici and "31 unità" not in fisici
    assert "T sicurezza 31 unità interno (Ente estero)" in sicurezza
    assert "orientativ" not in sicurezza.replace("non sono valori orientativi", "")
    assert "BLOCCANTI" in ai.TITOLO_SICUREZZA and "piano HACCP" in ai.TITOLO_SICUREZZA


def test_valore_di_sicurezza_senza_fonte_puntuale():
    _, sicurezza = _blocchi()
    riga = next(r for r in sicurezza.split("\n") if r.startswith("  Prodotto di sicurezza:"))
    # la fonte della riga («Ente della riga») NON copre il valore di sicurezza
    # quarto giro (28/12): la stessa nota che la regola 5 chiede di riportare accanto al valore
    assert riga.endswith("· fonte da verificare — come limite di sicurezza vale il piano HACCP del locale"), riga
    assert "Ente della riga" not in riga


def test_valore_di_sicurezza_con_fonte_puntuale():
    _, sicurezza = _blocchi()
    riga = next(r for r in sicurezza.split("\n") if r.startswith("  Prodotto di sicurezza con fonte:"))
    assert riga == "  Prodotto di sicurezza con fonte: T sicurezza 32 unità · fonte puntuale: Norma di prova"


def test_fonte_della_riga_dichiarata_per_il_prodotto_non_per_ogni_valore():
    fisici, _ = _blocchi()
    riga = next(r for r in fisici.split("\n") if r.startswith("  Prodotto di sicurezza:"))
    assert "pH 2.1-2.2" in riga and "Aw 0.5-0.6" in riga
    assert riga.endswith("· fonte indicata per il prodotto, non valore per valore: Ente della riga")
    # una riga con solo il valore di sicurezza non lascia una riga vuota fra i parametri orientativi
    assert "Prodotto di sicurezza con fonte" not in fisici


def test_cerca_contesto_porta_la_fonte_puntuale():
    assert "t_sicurezza_fonte" in ai.CHIAVI_FISICHE and "CHIAVI_FISICHE" in inspect.getsource(ai.cerca_contesto)


# ───────────────────────── 6. stato «verificato» ─────────────────────────

def test_nessun_blocco_si_dichiara_verificato_e_il_motivo_e_scritto():
    p = ai.costruisci_prompt("domanda di prova", CONTESTO_COMPLETO, lang="it")
    assert formule_di_certezza(p) == []
    src = inspect.getsource(ai)
    assert "Stato «verificato» (V): NON esiste nei dati di oggi" in src


# ───────────────────────── 7. impronta con le etichette dei blocchi ─────────────────────────

# 28/12, quarto giro: regola 5 (i valori non si tacciono, nota «fonte da verificare»), regola B col suo stato,
# etichetta del blocco senza fonte, schede con identificatori interi.
# 29/12 (correzioni del collaudo C1): regole 12-14, nota HACCP solo dove serve, leva con stima dichiarata,
# correzioni di miti delle guide nell'impronta (era 02ed6a94…).
# 29/12, revisione interna #875: regole 12 e 14 riscritte, precedenza della nota HACCP, mito dello shake
# «1–2 minuti» (era 39e737ae…).
# 29/12, PR chat-mai-vuote: regola 15 (tempo × temperatura su alimento a rischio, colore della carne), riga
# «nei riferimenti di Matter», intestazione dei riferimenti di sicurezza del grounding (era 532773d4…).
# 29/12, revisione interna #877: regola 15 con latticini e riso cotto, riga «nei riferimenti di Matter» che
# non zittisce la fonte, regola «dopo il risultato di uno strumento», cornice della ricetta salvata o no
# (era d3aec169…).
# 29/12, PR chat-seguito-877: regola «prima frase» in IT/EN/ES (la nota sulla fonte o sullo stato non apre mai
# la risposta) (era 6b10be24…).
IMPRONTA = "54cfe534064cd7b6e487dae5351fa343c30708d8b12241e8490901bfbd72a90e"


def test_impronta_fissata():
    assert C.impronta_testo_sha256() == IMPRONTA == hashlib.sha256(C.impronta_testo().encode("utf-8")).hexdigest()


def test_impronta_attraversa_ogni_blocco():
    t = C.impronta_testo()
    # le etichette con lo stato neutro (terzo giro) entrano con lo stato IT (ai.con_stato)
    for etichetta in (ai.con_stato(ai.STATO_NUMERI_FENOMENO), ai.con_stato(ai.STATO_NUMERI_PRODOTTI),
                      ai.con_stato(ai.STATO_NUMERI_ERRORI), ai.con_stato(ai.STATO_NUMERI_FISICI).strip("\n"),
                      ai.con_stato(ai.FONTE_NON_INDICATA), ai.FONTE_DELLA_RIGA,
                      ai.TITOLO_SICUREZZA.strip("\n"), ai.SICUREZZA_SENZA_FONTE, ai.SICUREZZA_FONTE_PUNTUALE,
                      RC.INTESTAZIONE_GROUNDING, RC.STATO_RICETTA, RC.STATO_MEMORIA, RC.STATO_GUIDA,
                      RC.STATO_SCHEDA_FENOMENO, RC.STATO_SCHEDA_INGREDIENTE,
                      RC.MANIFEST_RICETTE):
        assert etichetta in t, etichetta[:60]


@pytest.mark.parametrize("modulo,nome", [
    (ai, "STATO_NUMERI_FENOMENO"), (ai, "STATO_NUMERI_PRODOTTI"), (ai, "STATO_NUMERI_ERRORI"),
    (ai, "STATO_NUMERI_FISICI"), (ai, "FONTE_NON_INDICATA"), (ai, "FONTE_DELLA_RIGA"),
    (ai, "TITOLO_SICUREZZA"), (ai, "SICUREZZA_SENZA_FONTE"), (ai, "SICUREZZA_FONTE_PUNTUALE"),
    (RC, "STATO_RICETTA"), (RC, "STATO_MEMORIA"), (RC, "STATO_GUIDA"),
    (RC, "STATO_SCHEDA_FENOMENO"), (RC, "STATO_SCHEDA_INGREDIENTE"),
    (RC, "MANIFEST_RICETTE"),
])
def test_cambiare_un_etichetta_cambia_l_impronta(monkeypatch, modulo, nome):
    monkeypatch.setattr(modulo, nome, getattr(modulo, nome) + " (cambiata)")
    assert C.impronta_testo_sha256() != IMPRONTA


def test_cambiare_l_intestazione_dello_strumento_cambia_l_impronta(monkeypatch):
    # lo strumento usa la sua copia dell'intestazione (uguale a quella della chat: c'è un test)
    monkeypatch.setitem(C.INTESTAZIONE_GROUNDING, "attuale", C.INTESTAZIONE_GROUNDING["attuale"] + " (cambiata)")
    assert C.impronta_testo_sha256() != IMPRONTA
