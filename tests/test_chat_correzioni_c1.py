"""Correzioni della chat dopo il collaudo C1 del 29/12 (docs/c1/collaudo-29-12/VALUTAZIONE-C1-29-12.md),
per CLASSE e non per singola domanda.

1. Verdetto di sicurezza netto PRIMA del rimando al piano HACCP per un alimento già esposto a una
   condizione pericolosa nota (regola 12, IT/EN/ES).
2. Risposta senza contenuto (vuota, solo marcatori come «<reasoning>», rifiuto): mai mostrata; un secondo
   tentativo; poi errore onesto con codice di riferimento e quota rimborsata (/chiedi e /chiedi/stream).
3. Correzioni di miti nelle guide di dominio, ognuna con la sua fonte, e regola 13 (premessa falsa o
   dubbia: dirlo prima di rispondere).
4. Nota HACCP solo dove serve (non su riposo della carne, diluizione…).
5. Numeri di tempi e gesti fuori dal contesto: stima propria dichiarata o niente numero (regola 14).

Le domande di questi test sono scritte apposta e diverse da quelle di ogni collaudo. Nessuna chiamata
a un modello: AI SIMULATA. Le prove sulle rotte usano il Postgres usa-e-getta dei test della chat
(tests/test_chiedi_token.prepara); senza PostgreSQL vengono saltate."""
import json
import re

import pytest

import ai
import ai_gateway as GW
import collaudo_esteso as C
import routes.chat as RC

from quaderno_account_ambiente import pg_q  # noqa: F401

LINGUE = ["it", "en", "es"]
SEP = "\n\nCONTESTO DAL GRAFO:\n"


def _istruzioni(lang):
    return ai.costruisci_prompt("domanda di prova", {"fenomeni": []}, lang=lang).split(SEP, 1)[0]


def _riga(lang, ancora):
    righe = [r for r in _istruzioni(lang).split("\n") if r.startswith(ancora)]
    assert len(righe) == 1, (lang, ancora, len(righe))
    return righe[0]


# ═════════════════════════ 1. verdetto di sicurezza prima del piano ═════════════════════════
VERDETTO = {
    "it": ("12. ALIMENTO DEPERIBILE GIÀ ESPOSTO", ("lasciato fuori dal frigo", "riscaldato più volte", "raffreddato",
                                        "«va scartato»", "«non servirlo»", "piano HACCP", "solo DOPO",
                                        "non lasciare la decisione aperta", "non proporre di misurare")),
    "en": ("12. PERISHABLE FOOD ALREADY EXPOSED", ("left out of the fridge", "reheated several times", "cooled slowly",
                                        "«it must be discarded»", "«do not serve it»", "HACCP plan", "only AFTER",
                                        "do not leave the decision open", "do not suggest measuring")),
    "es": ("12. ALIMENTO PERECEDERO YA EXPUESTO", ("dejado fuera de la nevera", "recalentado varias veces",
                                        "enfriado lentamente", "«hay que desecharlo»", "«no lo sirvas»",
                                        "plan HACCP", "solo DESPUÉS", "no dejes la decisión abierta",
                                        "no propongas medir")),
}
PRIMA_DEL_PIANO = {"it": ("«va scartato»", "piano HACCP"), "en": ("«it must be discarded»", "HACCP plan"),
                   "es": ("«hay que desecharlo»", "plan HACCP")}


@pytest.mark.parametrize("lang", LINGUE)
def test_regola_verdetto_di_sicurezza_in_tre_lingue(lang):
    ancora, elementi = VERDETTO[lang]
    riga = _riga(lang, ancora)
    assert [e for e in elementi if e not in riga] == []
    # il verdetto viene PRIMA del rimando al piano, nella regola stessa
    verdetto, piano = PRIMA_DEL_PIANO[lang]
    assert riga.index(verdetto) < riga.index(piano)


# ═════════════════════════ 3b. premessa falsa o dubbia ═════════════════════════
PREMESSA = {
    "it": ("13. PREMESSA DELLA DOMANDA", ("falsa o dubbia", "nella prima frase", "prima di rispondere",
                                          "«sempre»")),
    "en": ("13. PREMISE OF THE QUESTION", ("false or doubtful", "in the first sentence", "before answering",
                                           "«always»")),
    "es": ("13. PREMISA DE LA PREGUNTA", ("falsa o dudosa", "en la primera frase", "antes de responder",
                                          "«siempre»")),
}


@pytest.mark.parametrize("lang", LINGUE)
def test_regola_premessa_in_tre_lingue(lang):
    ancora, elementi = PREMESSA[lang]
    assert [e for e in elementi if e not in _riga(lang, ancora)] == []


# ═════════════════════════ 5. numeri di tempi e gesti fuori dal contesto ═════════════════════════
NUMERI = {
    "it": ("14. NUMERI SOLO DA UNA FONTE", ("secondi di shake", "minuti di riposo", "calcolo dichiarato",
                                            "«stima: il X% di Y ml è circa Z ml»", "confronto relativo",
                                            "Nessun numero dalla tua memoria presentato come dato",
                                            "nemmeno come stima",
                                            "Nessun numero di sicurezza", "dal contesto con il suo stato")),
    "en": ("14. NUMBERS ONLY FROM A SOURCE", ("seconds of shaking", "minutes of resting", "declared calculation",
                                              "«estimate: X% of Y ml is about Z ml»", "relative comparison",
                                              "No number from your memory presented as a datum",
                                              "not even as an estimate",
                                              "No safety number", "from the context with its status")),
    "es": ("14. NÚMEROS SOLO DE UNA FUENTE", ("segundos de agitado", "minutos de reposo", "cálculo declarado",
                                              "«estimación: el X% de Y ml es unos Z ml»", "comparación relativa",
                                              "Ningún número de tu memoria presentado como dato",
                                              "ni siquiera como estimación",
                                              "Ningún número de seguridad", "del contexto con su estado")),
}
LEVA = {"it": ("2) Il punto di viraggio", "solo se è nel contesto o nella domanda, o se lo calcoli da loro mostrando il calcolo"),
        "en": ("2) The tipping point", "only if it is in the context or the question, or if you calculate it from them showing the calculation"),
        "es": ("2) El punto de viraje", "solo si está en el contexto o en la pregunta, o si lo calculas a partir de ellos mostrando el cálculo")}


@pytest.mark.parametrize("lang", LINGUE)
def test_regola_numeri_fuori_dal_contesto_in_tre_lingue(lang):
    ancora, elementi = NUMERI[lang]
    assert [e for e in elementi if e not in _riga(lang, ancora)] == []


@pytest.mark.parametrize("lang", LINGUE)
def test_il_valore_di_partenza_della_leva_e_una_stima_dichiarata(lang):
    """Le istruzioni di prosa chiedevano «un valore di partenza concreto» senza dire da dove: da lì i
    «12-15 secondi» senza stato. Revisione #875: in cifre solo dal contesto, dalla domanda o da un
    calcolo mostrato; nessun «valore di partenza concreto» da inventare."""
    ancora, frase = LEVA[lang]
    riga = _riga(lang, ancora)
    assert frase in riga
    assert not re.search(r"valore di partenza concreto|concrete starting value|valor de partida concreto", riga)


# ═════════════════════════ 4. nota HACCP solo dove serve ═════════════════════════
NOTA = {
    "it": ("SICUREZZA ALIMENTARE (HACCP): aggiungi la nota SOLO", ("SOLA tecnica", "riposo della carne", "diluizione",
                                                                  "anche se parlano di carne"),
           "Quando e SOLO quando scatta"),
    "en": ("FOOD SAFETY (HACCP): add the note ONLY", ("technique or quality ONLY", "resting meat", "dilution",
                                                      "even if they mention meat"),
           "When and ONLY when it triggers"),
    "es": ("SEGURIDAD ALIMENTARIA (HACCP): añade la nota SOLO", ("SOLO de técnica", "reposo de la carne", "dilución",
                                                                 "aunque hablen de carne"),
           "Cuando y SOLO cuando se activa"),
}


@pytest.mark.parametrize("lang", LINGUE)
def test_nota_haccp_esclusa_fuori_dalla_sicurezza(lang):
    ancora, elementi, quando = NOTA[lang]
    riga = _riga(lang, ancora)
    assert [e for e in elementi if e not in riga] == []
    assert riga.index(elementi[0]) < riga.index(quando)


# ═════════════════════════ parità delle regole nuove (CONT-23) ═════════════════════════
@pytest.mark.parametrize("lang", LINGUE)
def test_regole_nuove_nella_mappa_di_parita(lang):
    ancore = ai.PARITA_REGOLE["regole_scientifiche"][lang]
    for n in ("12. ", "13. ", "14. "):
        assert any(a.startswith(n) for a in ancore), (lang, n)
        assert any(r.startswith(n) for r in _istruzioni(lang).split("\n")), (lang, n)
    assert len({len(ai.PARITA_REGOLE["regole_scientifiche"][x]) for x in LINGUE}) == 1


def test_lunghezza_delle_istruzioni_sotto_controllo():
    """Misurata il 29/12: IT 12.862 → 15.037 caratteri, EN 9.011 → 11.148, ES 9.157 → 11.366. Dopo la
    revisione interna #875 (regole 12 e 14 riscritte, precedenza della nota HACCP): IT 16.291, EN 12.416,
    ES 12.673. PR chat-mai-vuote (regola 15 tempo × temperatura, riga «nei riferimenti di Matter»): IT 17.900,
    EN 13.927, ES 14.302. Tetto largo, per accorgersi di una crescita non voluta. PR chat-seguito-877 (regola
    «prima frase» in tre lingue, crescita voluta): IT 18.264 → 18.712, EN 14.265 → 14.722, ES 14.675 → 15.149."""
    assert len(_istruzioni("it")) < 19000
    assert len(_istruzioni("en")) < 15000 and len(_istruzioni("es")) < 15500


# ═════════════════════════ 3. correzioni di miti nelle guide di dominio ═════════════════════════
def _tutti_i_miti():
    return [m for k in sorted(RC._MITI_CORRETTI) for m in RC._MITI_CORRETTI[k]]

CONTENUTO_MITI = {
    "lattosio_non_caramella": ("non caramella", "Maillard", "proteine del siero", "gusto di cotto"),
    "riposo_carne_succhi": ("non è il meccanismo", "calore residuo", "si addensano", "è discusso"),
    "shake_diluisce_sempre": ("non è una regola", "Non c'è freddo senza diluizione", "col peso"),
}


def test_ogni_mito_ha_testo_e_fonte_verificata():
    assert {m["id"] for m in _tutti_i_miti()} == set(CONTENUTO_MITI)
    for m in _tutti_i_miti():
        assert m["fonte"].strip() and "verificare" not in m["fonte"].lower(), m["id"]
        assert [e for e in CONTENUTO_MITI[m["id"]] if e not in m["testo"]] == [], m["id"]
    fonti = " ".join(m["fonte"] for m in _tutti_i_miti())
    assert "McGee" in fonti and "Arnold" in fonti


# domande scritte per questi test (nessuna viene da un collaudo)
MITI_SI = [
    ("Il latte per il flat white, se lo spingo troppo col vapore, sa di cotto: perché?", "lattosio_non_caramella"),
    ("Why does steamed milk taste cooked when I push it too hot?", "lattosio_non_caramella"),
    ("Faccio riposare la costata dopo la griglia: a cosa serve davvero?", "riposo_carne_succhi"),
    ("Should I rest a roast chicken before carving it?", "riposo_carne_succhi"),
    ("Shakerato o mescolato, quale dei due annacqua di più un Daiquiri?", "shake_diluisce_sempre"),
]
MITI_NO = [
    "Il latte di cocco va bene nel curry?",                         # latte senza calore
    "Quanto deve riposare l'impasto della pizza?",                 # riposo senza carne
    "Come faccio un dry shake con l'albume per avere più schiuma?",  # shake senza diluizione
    "Che bicchiere uso per un Negroni?",
]


@pytest.mark.parametrize("domanda,atteso", MITI_SI)
def test_il_mito_entra_quando_la_domanda_ne_tocca_il_tema(domanda, atteso):
    assert [m["id"] for m in RC._miti_pertinenti(domanda)] == [atteso]
    blocco = RC._contesto_knowledge_module(domanda, {"fenomeni": []})
    assert RC.TITOLO_MITI in blocco
    m = next(x for x in _tutti_i_miti() if x["id"] == atteso)
    assert f"- {m['testo']} Fonte: {m['fonte']}." in blocco


@pytest.mark.parametrize("domanda", MITI_NO)
def test_il_mito_non_entra_fuori_tema(domanda):
    assert RC._miti_pertinenti(domanda) == []
    assert RC.TITOLO_MITI not in RC._contesto_knowledge_module(domanda, {"fenomeni": []})


def test_le_guide_di_prima_restano_identiche():
    # la guida del dominio entra come prima; le correzioni si aggiungono dopo, solo se pertinenti
    b = RC._contesto_knowledge_module("Quanto deve riposare l'impasto della pizza?", {"fenomeni": []})
    assert b.startswith("\n\n" + RC._KNOWLEDGE_MODULES["panificazione"])


def test_correzioni_di_miti_nell_impronta_del_collaudo_esteso(monkeypatch):
    assert RC._testo_miti(_tutti_i_miti()) in C.impronta_testo()
    prima = C.impronta_testo_sha256()
    monkeypatch.setitem(RC._MITI_CORRETTI["bar"][0], "testo", RC._MITI_CORRETTI["bar"][0]["testo"] + " (cambiata)")
    assert C.impronta_testo_sha256() != prima


# ═════════════════════════ 2. risposte senza contenuto ═════════════════════════
@pytest.mark.parametrize("testo,vuoto", [
    (None, True), ("", True), ("   \n", True), ("<reasoning>", True), ("<reasoning></reasoning>\n", True),
    ("<thinking/> ** —", True), ("Sì.", False), ("<reasoning>Il calore scioglie", False), ("pH < 4", False),
    ("<pH>", False), ("<4,6", False), ("<REASONING>\n</Answer>", True),
])
def test_testo_senza_contenuto(testo, vuoto):
    assert GW.testo_senza_contenuto(testo) is vuoto


VERA = "Risposta simulata del modello, abbastanza lunga da superare la soglia dello streaming."
RIFIUTO = [{"tipo": "testo", "delta": "<reasoning>"}, {"tipo": "stop", "stop_reason": "refusal"}]
MARCATORI = [{"tipo": "testo", "delta": "<reasoning>"}, {"tipo": "testo", "delta": "</reasoning>\n"},
             {"tipo": "stop", "stop_reason": "end_turn"}]
VUOTA = [{"tipo": "testo", "delta": "  "}, {"tipo": "stop", "stop_reason": "end_turn"}]
GIRO_VERO = [{"tipo": "testo", "delta": VERA[:30]}, {"tipo": "testo", "delta": VERA[30:]},
             {"tipo": "stop", "stop_reason": "end_turn"}]
MESSAGGIO = {"it": "Non è arrivata una risposta utilizzabile a questa domanda, nemmeno al secondo tentativo.",
             "en": "No usable answer arrived for this question, not even on the second attempt.",
             "es": "No ha llegado una respuesta utilizable a esta pregunta, ni siquiera en el segundo intento."}
CODICE = {"it": r"Codice di riferimento: [0-9A-F]{8}", "en": r"Reference code: [0-9A-F]{8}",
          "es": r"Código de referencia: [0-9A-F]{8}"}
DEV = "88888888-8888-4888-8888-888888888888"
DOMANDA = "Domanda di prova per le risposte senza contenuto."


@pytest.fixture(scope="module")
def amb(pg_q):  # noqa: F811
    from quaderno_account_ambiente import nuovo_db
    from test_chiedi_token import prepara
    nuova, dsn = nuovo_db(pg_q)
    with pytest.MonkeyPatch.context() as mp:
        app, reg, tok = prepara(mp, nuova, dsn, "http://127.0.0.1")
        yield {"c": app.test_client(), "reg": reg, "tok": tok, "nuova": nuova}


@pytest.fixture
def a(amb):
    from test_chiedi_token import azzera
    azzera(amb["nuova"], amb["reg"])
    return amb


def _righe(a):
    c = a["nuova"]()
    cur = c.cursor()
    cur.execute("SELECT COUNT(*) FROM trial_chat")
    n = cur.fetchone()[0]
    c.close()
    return n


def _copione_stream(monkeypatch, giri):
    """Il «modello» dello streaming risponde, chiamata dopo chiamata, coi giri dati (l'ultimo si ripete)."""
    chiamate = []

    def stream(model, messages, **k):
        chiamate.append(model)
        if k.get("riporta_modello"):
            yield {"tipo": "modello", "model": model}
        for ev in giri[min(len(chiamate), len(giri)) - 1]:
            yield ev
    monkeypatch.setattr(GW, "_anthropic_stream", stream)
    return chiamate


def _copione_call(monkeypatch, risposte):
    chiamate = []

    def call(model, messages, **k):
        chiamate.append(model)
        return risposte[min(len(chiamate), len(risposte)) - 1], {}
    monkeypatch.setattr(GW, "_anthropic_call", call)
    return chiamate


def _stream(a, lang="it", intestazioni=None, query=""):
    from test_chiedi_token import _h
    h = _h(DEV)
    h.update(intestazioni or {})
    r = a["c"].post(f"/chiedi/stream?lang={lang}{query}", headers=h, data=json.dumps({"domanda": DOMANDA}))
    return [json.loads(x[5:].strip()) for x in r.get_data(as_text=True).split("\n") if x.startswith("data:")]


def _testo(ev):
    return "".join(e.get("delta", "") for e in ev if e.get("tipo") == "token")


def test_stream_rifiuto_poi_risposta_vera_si_mostra_solo_la_vera(a, monkeypatch):
    chiamate = _copione_stream(monkeypatch, [RIFIUTO, GIRO_VERO])
    ev = _stream(a)
    assert _testo(ev) == VERA
    assert "<" not in _testo(ev)
    assert ev[-1]["tipo"] == "done" and not [e for e in ev if e.get("tipo") == "error"]
    assert len(chiamate) == 2
    assert _righe(a) == 1                       # risposta vera: la domanda conta


@pytest.mark.parametrize("giro", [RIFIUTO, MARCATORI, VUOTA], ids=["rifiuto", "marcatori", "vuota"])
@pytest.mark.parametrize("lang", LINGUE)
def test_stream_due_volte_senza_contenuto_errore_onesto_quota_intatta(a, monkeypatch, giro, lang):
    chiamate = _copione_stream(monkeypatch, [giro])
    ev = _stream(a, lang)
    assert not [e for e in ev if e.get("tipo") in ("token", "done", "widget")]
    err = [e for e in ev if e.get("tipo") == "error"]
    assert len(err) == 1 and err[0]["codice"] == "risposta_vuota"
    assert MESSAGGIO[lang] in err[0]["messaggio"] and re.search(CODICE[lang], err[0]["messaggio"])
    assert err[0]["rif"] in err[0]["messaggio"] and err[0]["quota_rimborsata"] is True
    assert "<reasoning>" not in json.dumps(ev, ensure_ascii=False)
    assert len(chiamate) == 2                   # un solo nuovo tentativo
    assert _righe(a) == 0


def test_stream_marcatore_iniziale_tolto_e_testo_lungo_scorre_a_pezzi(a, monkeypatch):
    pezzi = [{"tipo": "testo", "delta": "<reasoning>"}] + [
        {"tipo": "testo", "delta": f"Frase numero {i} della risposta vera, con parole. "} for i in range(8)]
    chiamate = _copione_stream(monkeypatch, [pezzi + [{"tipo": "stop", "stop_reason": "end_turn"}]])
    ev = _stream(a)
    assert "<reasoning>" not in _testo(ev) and _testo(ev).startswith("Frase numero 0")
    assert len([e for e in ev if e.get("tipo") == "token"]) > 2     # dopo la soglia scorre come prima
    assert len(chiamate) == 1 and ev[-1]["tipo"] == "done"


def test_stream_risposta_breve_ma_vera_si_mostra(a, monkeypatch):
    chiamate = _copione_stream(monkeypatch, [[{"tipo": "testo", "delta": "Sì, va scartato."},
                                              {"tipo": "stop", "stop_reason": "end_turn"}]])
    ev = _stream(a)
    assert _testo(ev) == "Sì, va scartato." and len(chiamate) == 1 and ev[-1]["tipo"] == "done"


def test_stream_collaudo_registra_la_risposta_vuota(a, monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "segreto-finto-per-il-test-0123456789")
    chiamate = _copione_stream(monkeypatch, [RIFIUTO])
    ev = _stream(a, intestazioni={"X-Admin-Secret": "segreto-finto-per-il-test-0123456789"},
                 query="&collaudo=sonnet")
    fine = [e for e in ev if e.get("tipo") == "collaudo_fine"]
    assert fine and fine[0]["esito_server"] == "risposta_vuota" and fine[0]["chiamate"] == 2
    assert [e["codice"] for e in ev if e.get("tipo") == "error"] == ["risposta_vuota"]
    assert not [e for e in ev if e.get("tipo") in ("token", "done")]
    assert len(chiamate) == 2


def _testo_call(t, stop="end_turn"):
    return {"content": [{"type": "text", "text": t}], "stop_reason": stop}


def _chiedi(a, lang="it"):
    from test_chiedi_token import _h
    r = a["c"].post("/chiedi", headers=_h(DEV), data=json.dumps({"domanda": DOMANDA, "lang": lang}))
    return r.status_code, r.get_json()


def test_chiedi_rifiuto_poi_risposta_vera(a, monkeypatch):
    chiamate = _copione_call(monkeypatch, [_testo_call("<reasoning>", "refusal"), _testo_call(VERA)])
    st, d = _chiedi(a)
    assert st == 200 and d["risposta"] == VERA
    assert len(chiamate) == 2 and _righe(a) == 1


@pytest.mark.parametrize("risposta", [_testo_call("<reasoning>", "refusal"), _testo_call("<reasoning>"),
                                      _testo_call(""), _testo_call("Non posso aiutarti.", "refusal")],
                         ids=["rifiuto", "marcatori", "vuota", "rifiuto-con-testo"])
@pytest.mark.parametrize("lang", LINGUE)
def test_chiedi_due_volte_senza_contenuto_errore_onesto_quota_intatta(a, monkeypatch, risposta, lang):
    chiamate = _copione_call(monkeypatch, [risposta])
    st, d = _chiedi(a, lang)
    assert st == 503 and d["codice"] == "risposta_vuota" and "risposta" not in d
    assert MESSAGGIO[lang] in d["messaggio"] and re.search(CODICE[lang], d["messaggio"])
    assert d["quota_rimborsata"] is True
    assert len(chiamate) == 2 and _righe(a) == 0


def test_chiedi_marcatori_tolti_da_una_risposta_vera(a, monkeypatch):
    chiamate = _copione_call(monkeypatch, [_testo_call("<reasoning>" + VERA)])
    st, d = _chiedi(a)
    assert st == 200 and d["risposta"] == VERA and len(chiamate) == 1


def test_chiedi_servizio_giu_resta_ai_non_disponibile_senza_nuovo_tentativo(a, monkeypatch):
    """Una rete o una chiave che non va non è una risposta vuota: errore come nella #870."""
    chiamate = []

    def rotta(model, *x, **k):
        chiamate.append(model)
        raise ValueError("servizio finto giù")
    monkeypatch.setattr(GW, "_anthropic_call", rotta)
    st, d = _chiedi(a)
    # #877 secondo giro (titolare 29/12 14:40): prima dell'errore, l'altro modello Anthropic collaudato (prima
    # una sola chiamata, poi GPT nel gateway); nessun nuovo tentativo di /chiedi oltre a quello del gateway
    assert st == 503 and d["codice"] == "ai_non_disponibile" and chiamate == [GW._MODEL_HAIKU, GW._MODEL_SONNET]
