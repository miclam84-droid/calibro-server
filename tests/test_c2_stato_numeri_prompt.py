"""C2 — stato dei numeri nel prompt della chat (ripresa della #786, 27/12/2026).

Direzione C1 del 23/12 e regole AI-1, AI-2, CONT-2, CONT-25: la chat deve poter dire, per ogni
numero, se è verificato (fonte e condizioni), orientativo, un'ipotesi o un dato mancante. Per
farlo il modello deve ricevere ogni numero con il suo stato. Prima di questa PR:
- le istruzioni chiedevano i «numeri-bersaglio esatti» (IT) e gli «exact target numbers» (EN/ES);
- due «regole inviolabili» portavano numeri senza fonte (pH della pasta madre, latte del cappuccino);
- i blocchi del contesto (fenomeni, prodotti, errori, parametri fisici) non dicevano lo stato;
- la ricetta arrivava come «Ricetta certificata di riferimento»;
- guide di dominio, misure del Quaderno e scheda aperta non dicevano da dove venivano i numeri.

Test sul solo testo del prompt costruito: modello finto, nessuna chiamata all'API. Nessuna domanda
di collaudo nuova: le rotte usano la domanda pubblica già presente in test_q3q4_intestazione_grounding.
I numeri dei dati finti qui sotto sono segnaposto senza significato scientifico.
"""
import re

import pytest

import ai
import ai_gateway as GW
import routes.chat as RC

SEP = "\n\nCONTESTO DAL GRAFO:\n"
DOMANDA_ROTTE = "Il mio Negroni mescolato è troppo acquoso, perché?"   # già in test_q3q4_intestazione_grounding
STATI = ("orientativ", "non verificat")
# Formule che chiedono di usare un numero come esatto o certo, in qualunque lingua della chat.
FORMULE_VIETATE = ("ESATTAMENTE", "NON negoziabil", "non negoziabil", "PARAMETRI VERIFICATI",
                   "numeri-bersaglio esatti", "numero-bersaglio esatto", "exact target number",
                   "números exactos", "número objetivo exacto", "certificata di riferimento")


def _parti(lang="it", contesto=None, domanda="domanda di prova"):
    p = ai.costruisci_prompt(domanda, contesto or {"fenomeni": []}, lang=lang)
    sistema, resto = p.split(SEP, 1)
    return sistema, resto


def _segmenti_con_numeri(prompt):
    """Blocchi di contesto con almeno una cifra. Esclusi: istruzioni di sistema, domanda e regola B
    (testo fisso), manifest dell'app (conteggi delle sezioni, non dati scientifici) e abbinamenti
    (nomi di molecole, nessuna misura)."""
    ctx = prompt.split(SEP.strip("\n") + "\n", 1)[1] if SEP.strip("\n") in prompt else prompt
    if "\n\nDOMANDA:" in ctx and "\n\nRISPOSTA:" in ctx:
        ctx = ctx.split("\n\nDOMANDA:", 1)[0] + ctx.split("\n\nRISPOSTA:", 1)[1]
    pezzi = re.split(r"\n(?=### )|\n\n(?=GUIDA |VALORI DI RIFERIMENTO|MAPPA DELLE FUNZIONI)", ctx)
    return [s for s in pezzi if re.search(r"\d", s)
            and not s.lstrip().startswith(("MAPPA DELLE FUNZIONI", "### Abbinamenti aromatici"))]


def _senza_stato(prompt):
    return [s[:120] for s in _segmenti_con_numeri(prompt) if not any(k in s for k in STATI)]


# ───────────────────────── istruzioni ─────────────────────────

@pytest.mark.parametrize("lang", ["it", "en", "es"])
def test_nessuna_istruzione_chiede_numeri_esatti_o_certi(lang):
    sistema, utente = _parti(lang)
    for f in FORMULE_VIETATE:
        assert f not in sistema + utente, (lang, f)


@pytest.mark.parametrize("lang,frase", [
    ("it", "con lo stato scritto accanto"),
    ("en", "with the status written next to"),
    ("es", "con el estado escrito al lado"),
])
def test_istruzioni_chiedono_di_rispettare_lo_stato_del_numero(lang, frase):
    sistema, _ = _parti(lang)
    assert frase in sistema
    assert sistema.count(frase) == 1


def test_regole_con_numeri_senza_fonte_tolte():
    # 28/12, revisione interna: non etichettate ma tolte (registro R786-01/02); vedi test_786_revisione_interna
    sistema, _ = _parti("it")
    assert "Pasta madre: pH ottimale" not in sistema and "Latte per cappuccino: temperatura target" not in sistema


def test_sicurezza_e_q3q4_invariate():
    # le etichette C2 non toccano la regola B (sicurezza) né le righe Q4
    sistema, utente = _parti("it")
    assert sistema.count(ai.REGOLA_B_SICUREZZA.split("\n")[3]) == 1
    assert utente.endswith("\n\n" + ai.REGOLA_B_SICUREZZA.rstrip("\n") + "\n\nRISPOSTA:")
    assert "i riferimenti non concordano" in sistema


# ───────────────────────── contesto del grafo (ai.costruisci_prompt) ─────────────────────────

CONTESTO_FINTO = {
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
    ],
}


def test_ogni_blocco_del_grafo_dice_lo_stato_dei_numeri():
    _, utente = _parti("it", CONTESTO_FINTO)
    # terzo giro della #786 (28/12): stato neutro e prudente, mai «orientativi» d'ufficio
    n = "stato non verificato — se riguarda la sicurezza alimentare, vale il piano HACCP del locale"
    assert ("### Fenomeno: Fenomeno di prova (cucina)\n"
            f"Stato dei numeri: {n}.\n") in utente
    assert f"Si manifesta in questi prodotti (numeri-bersaglio: {n}):" in utente
    assert f"Errori possibili e loro causa (numeri: {n}):" in utente
    assert f"### Parametri fisici ingredienti (dal dataset Matter; numeri: {n};" in utente
    assert "orientativ" not in utente.split("\n\nDOMANDA:", 1)[0]


def test_parametri_fisici_fonte_riga_per_riga():
    _, utente = _parti("it", CONTESTO_FINTO)
    riga_con = next(r for r in utente.split("\n") if "Ingrediente con fonte" in r)
    riga_senza = next(r for r in utente.split("\n") if "Ingrediente senza fonte" in r)
    assert "fonte indicata per il prodotto, non valore per valore: Ente di prova" in riga_con
    assert "non verificat" not in riga_con
    assert "fonte non indicata (stato non verificato — se riguarda la sicurezza alimentare, vale il piano HACCP del locale)" in riga_senza


def test_contesto_del_grafo_senza_blocchi_muti():
    p = ai.costruisci_prompt("domanda di prova", CONTESTO_FINTO, lang="it")
    assert _segmenti_con_numeri(p)                     # il controllo vede davvero i blocchi
    assert _senza_stato(p) == []


# ───────────────────────── blocchi aggiunti da routes/chat.py ─────────────────────────

class _Righe:
    def __init__(self, righe):
        self._r = righe

    def fetchall(self):
        return self._r


class _DbFinto:
    """Risponde alla query delle ricette con una ricetta segnaposto; il resto è vuoto."""
    def execute(self, sql, params=()):
        if "FROM ricette" in sql:
            return _Righe([{"nome": "Ricetta di prova", "punto_critico": "punto di prova a 21 unità",
                            "numeri": {"campo_a": "22 unità"}}])
        return _Righe([])


def test_ricetta_non_certificata_e_con_lo_stato():
    b = RC._contesto_ricette_abbinamenti(_DbFinto(), "ricetta prova")
    assert "certificat" not in b
    assert b.startswith("\n\n### Ricetta di riferimento: Ricetta di prova (numeri della ricetta: fonte solo se "
                        "scritta accanto; stato non verificato — se riguarda la sicurezza alimentare, vale il piano HACCP del locale)")
    assert _senza_stato(b) == []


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


def test_misure_del_quaderno_sono_dati_dell_utente_non_verificati(monkeypatch):
    monkeypatch.setattr(RC, "DATABASE_URL", "postgres://finto")
    monkeypatch.setattr(RC, "_get_conn", lambda: _ConnFinta())
    monkeypatch.setattr(RC, "_release_conn", lambda c: None)
    b = RC._contesto_memoria_utente("00000000-0000-4000-8000-000000000000")
    assert "fenomeno di prova: 23unità" in b
    assert "misurate dall'utente: sono dati suoi, non verificati da Matter" in b
    assert _senza_stato(b) == []


@pytest.mark.parametrize("dominio,domanda", [
    ("bar", "Perché succede?"), ("pasticceria", "Perché succede?"), ("cucina", "Perché succede?"),
    ("caffetteria", "Perché succede?"), ("panificazione", "Perché succede nell'impasto?"),
])
def test_guide_di_dominio_dichiarano_numeri_orientativi_senza_fonte(dominio, domanda):
    # nome storico del test; dal terzo giro della #786 lo stato è neutro, non «orientativi»
    g = RC._contesto_knowledge_module(domanda, {"fenomeni": [{"domain": dominio}]})
    assert g.startswith("\n\n" + RC._KNOWLEDGE_MODULES[dominio])
    assert g.endswith("\n(Numeri di questa nota: fonte non indicata, stato non verificato — se riguarda la sicurezza alimentare, vale il piano HACCP del locale: "
                      "non presentarli come regola né come verificati.)")
    assert _senza_stato(g) == []


# ───────────────────────── prompt reale delle due rotte ─────────────────────────

@pytest.fixture
def app_client(monkeypatch):
    monkeypatch.delenv("ADMIN_SECRET", raising=False)
    monkeypatch.setattr(ai, "_haiku_raw", lambda prompt, max_tokens=600: "")   # estrazione termini: nessuna rete
    import app as A
    return A.app.test_client()


def _prompt_chiedi(app_client, monkeypatch, **extra):
    visti = []

    def finto_modello(prompt, history=None, **k):
        visti.append(prompt)
        return "risposta di prova"
    monkeypatch.setattr(RC, "chiedi_mistral", finto_modello)
    r = app_client.post("/chiedi", json={"domanda": DOMANDA_ROTTE, "lang": "it", **extra})
    assert r.status_code == 200, r.data[:300]
    assert len(visti) == 1
    return visti[0]


def _prompt_stream(app_client, monkeypatch):
    visti = []

    def finto_stream(model, messages, **k):
        visti.append((k.get("system") or "") + "\n\n" + messages[-1]["content"])
        yield {"tipo": "testo", "delta": "risposta di prova"}
        yield {"tipo": "stop", "stop_reason": "end_turn"}
    monkeypatch.setattr(GW, "_anthropic_stream", finto_stream)
    r = app_client.post("/chiedi/stream?lang=it", json={"domanda": DOMANDA_ROTTE})
    assert r.status_code == 200
    r.get_data()
    assert len(visti) == 1
    return visti[0]


@pytest.mark.parametrize("rotta", ["chiedi", "stream"])
def test_rotte_nessuna_formula_di_certezza_e_ogni_blocco_con_lo_stato(app_client, monkeypatch, rotta):
    p = (_prompt_chiedi if rotta == "chiedi" else _prompt_stream)(app_client, monkeypatch)
    for f in FORMULE_VIETATE:
        assert f not in p, f"{rotta}: resta «{f}»"
    assert "COCKTAIL NEGRONI (IBA)" in p                # il grounding arriva ancora
    assert _segmenti_con_numeri(p)                      # ci sono blocchi con numeri da controllare
    assert _senza_stato(p) == [], rotta


@pytest.mark.parametrize("scheda,atteso", [
    ({"fenomeno": "Fenomeno di prova", "target": "24 unità"},
     "(numero bersaglio della scheda, stato non verificato — se riguarda la sicurezza alimentare, vale il piano HACCP del locale: 24 unità)"),
    ({"ricetta": {"nome": "Ricetta di prova", "numeri": "25 unità"}},
     "[L'utente ha appena aperto la ricetta 'Ricetta di prova' (numeri della ricetta: fonte solo se scritta "
     "accanto; stato non verificato — se riguarda la sicurezza alimentare, vale il piano HACCP del locale)."),
    ({"ingrediente": {"nome": "Ingrediente di prova", "caratteristica": "valore 26 unità"}},
     "nel Laboratorio (numeri della scheda: fonte non indicata, stato non verificato — se riguarda la sicurezza alimentare, vale il piano HACCP del locale)."),
    # Planner: il food cost dal client non entra più (ramo tolto il 28/12, secondo giro della #786)
    ({"planner": {"ricette": ["Piatto di prova"], "food_cost_giorno": 27}},
     "[L'utente ha pianificato un menu di 1 piatti nel Planner: Piatto di prova. Rispondi su QUESTO menu"),
])
def test_scheda_aperta_porta_lo_stato_dei_suoi_numeri(app_client, monkeypatch, scheda, atteso):
    p = _prompt_chiedi(app_client, monkeypatch, contesto=scheda)
    assert atteso in p
