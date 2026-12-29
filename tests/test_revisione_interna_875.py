"""Revisione interna della PR #875 (correzioni del collaudo C1), primo giro di correzioni.

P1-1  Dopo un RIFIUTO o una risposta senza contenuto di Claude, /chiedi NON passa a GPT-4o-mini: una sola
      riprova di Claude, poi l'errore onesto (come lo stream). GPT resta solo per gli errori di rete o di
      servizio. I test girano con GPT ATTIVO (finto ma pronto a rispondere), non disattivato.
P1-2  Regola 14 coerente con AI-1 e con la regola B: l'unica stima è un calcolo dichiarato su dati del
      contesto o della domanda; nessun numero dalla memoria; nessun numero di sicurezza fuori dal contesto.
P1-3  Nota HACCP: precedenza della sicurezza sull'esclusione delle domande di tecnica e qualità.
P2    Regola 12 solo per alimenti deperibili; stream: avviso finale se un rifiuto arriva dopo i primi
      token; elenco chiuso dei marcatori; mito dello shake «1–2 minuti»; «tagliat» non prende tagliatelle.

Le domande sono scritte apposta per questi test (nessuna viene da un collaudo). AI SIMULATA: nessuna
chiamata a un modello. I test sulle istruzioni sono lessicali (TEST-5): dicono che cosa c'è scritto, non
che cosa farà il modello; per quello serve il collaudo con AI vera (AI-6)."""
import json
import re

import pytest

import ai
import ai_gateway as GW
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


# ═════════════════════════ P1-1. nessun GPT dopo un rifiuto (gateway) ═════════════════════════
def _testo_call(t, stop="end_turn"):
    return {"content": [{"type": "text", "text": t}], "stop_reason": stop}


@pytest.fixture
def gpt_attivo(monkeypatch):
    """GPT-4o-mini ATTIVO: risponde sempre, e registra ogni chiamata."""
    chiamate = []

    def gpt(prompt, history=None, max_tokens=1500, sistema=None):
        chiamate.append(prompt)
        return "RISPOSTA DI GPT-4O-MINI, MODELLO NON COLLAUDATO"
    monkeypatch.setattr(GW, "_gpt_chat", gpt)
    return chiamate


def _claude(monkeypatch, risposte):
    chiamate = []

    def call(model, messages, **k):
        chiamate.append(model)
        r = risposte[min(len(chiamate), len(risposte)) - 1]
        if isinstance(r, Exception):
            raise r
        return r, {}
    monkeypatch.setattr(GW, "_anthropic_call", call)
    return chiamate


PROMPT_OPERATIVO = "REGOLE\n\nCONTESTO DAL GRAFO:\nctx\n\nDOMANDA: a che temperatura servo il sour?"
TOOL_USE = {"content": [{"type": "tool_use", "id": "t1", "input": {"calcolo": "x", "parametri": {}}}],
            "stop_reason": "tool_use"}


@pytest.mark.parametrize("risposte", [
    [_testo_call("<reasoning>", "refusal")],
    [_testo_call("Non posso aiutarti con questo.", "refusal")],
    [_testo_call("")],
    [_testo_call("<reasoning></reasoning>")],
    [TOOL_USE, _testo_call("<reasoning>", "refusal")],   # rifiuto nel giro dopo lo strumento
], ids=["rifiuto", "rifiuto-con-testo", "vuota", "marcatori", "rifiuto-dopo-strumento"])
def test_gateway_dopo_rifiuto_o_risposta_vuota_niente_gpt(monkeypatch, gpt_attivo, risposte):
    monkeypatch.setattr("motore.esegui", lambda *a, **k: {"ok": True})
    claude = _claude(monkeypatch, risposte)
    esito = {}
    assert GW.route_chat(PROMPT_OPERATIVO, modello=GW._MODEL_HAIKU, esito=esito) is None
    assert gpt_attivo == []                      # GPT pronto a rispondere, ma mai chiamato
    assert esito.get("senza_contenuto") is True
    # PR chat-mai-vuote: la continuazione dopo lo strumento ha il suo secondo tentativo (come lo stream), e
    # l'esito lo dice a /chiedi («continuazione», con gli stop_reason) perché non rifaccia tutto da capo
    # Revisione #877 (titolare 29/12 13:03): la continuazione ha la catena unica (continuazione, istruzione
    # esplicita, altro modello Anthropic collaudato): tre chiamate di Claude, i modelli nell'esito, mai GPT.
    # PR chat-seguito-877: «rif_avviso» = il codice dell'avviso al titolare, mostrato all'utente (un codice per episodio)
    assert set(esito) <= {"senza_contenuto", "continuazione", "stop_continuazione", "modelli_effettivi", "rif_avviso"}
    dopo_strumento = risposte[0] is TOOL_USE
    if dopo_strumento:
        assert esito["continuazione"] is True and esito["stop_continuazione"] == ["refusal"] * 3
        assert claude == [GW._MODEL_HAIKU] * 3 + [GW._MODEL_SONNET]
    else:
        # #877 secondo giro (titolare 29/12 14:40, ordine unico della chat): dopo una risposta senza contenuto
        # del modello del piano, l'altro modello Anthropic collaudato (prima: niente, la riprova la faceva /chiedi)
        assert claude == [GW._MODEL_HAIKU, GW._MODEL_SONNET]


def test_gateway_errore_di_rete_mai_gpt_altro_modello_anthropic(monkeypatch, gpt_attivo):
    """Su master (420db75) GPT partiva dopo un'eccezione di Claude e questo test lo voleva. #877, secondo giro:
    decisione del titolare (29/12 14:40) «togli GPT da tutto ciò che parla all'utente» → dopo un errore di rete
    del modello del piano, l'altro modello Anthropic collaudato; se fallisce anche lui, None (errore onesto)."""
    claude = _claude(monkeypatch, [ValueError("rete finta giù")])
    esito = {}
    assert GW.route_chat(PROMPT_OPERATIVO, esito=esito) is None
    assert gpt_attivo == [] and claude == [GW._MODEL_SONNET, GW._MODEL_HAIKU]
    assert esito["ai_non_disponibile"] is True


def test_gateway_ripiego_spento_niente_gpt_nemmeno_per_la_rete(monkeypatch, gpt_attivo):
    _claude(monkeypatch, [ValueError("rete finta giù")])
    assert GW.route_chat(PROMPT_OPERATIVO, ripiego=False) is None
    assert GW.route_chat("domanda semplice senza segnali", ripiego=False) is None
    assert gpt_attivo == []


@pytest.mark.parametrize("lang", LINGUE)
def test_nessuna_scorciatoia_gpt_nemmeno_senza_segnali_operativi(monkeypatch, gpt_attivo, lang):
    """Su master route_chat mandava a GPT PRIMA di Claude i prompt senza segnali operativi (_serve_tool), e questo
    test verificava solo che il prompt vero di /chiedi non la prendesse. #877, secondo giro (titolare 29/12
    14:40): la scorciatoia non esiste più (_serve_tool tolto); anche una domanda «semplice» va a Claude."""
    assert not hasattr(GW, "_serve_tool")
    claude = _claude(monkeypatch, [_testo_call("Risposta vera di Claude.")])
    assert GW.route_chat("chi ha inventato lo spritz?", modello=GW._MODEL_HAIKU) == "Risposta vera di Claude."
    assert GW.route_chat(ai.costruisci_prompt("Perché il pane è gommoso?", {"fenomeni": []}, lang=lang),
                         modello=GW._MODEL_HAIKU) == "Risposta vera di Claude."
    assert gpt_attivo == [] and claude == [GW._MODEL_HAIKU, GW._MODEL_HAIKU]


# ═════════════════════════ P1-1. /chiedi con GPT attivo (rotta Flask reale) ═════════════════════════
DEV = "87878787-8787-4878-8787-878787878787"
DOMANDA = "Domanda di prova per il rifiuto con GPT attivo."
MESSAGGIO = {"it": "Non è arrivata una risposta utilizzabile a questa domanda, nemmeno al secondo tentativo.",
             "en": "No usable answer arrived for this question, not even on the second attempt.",
             "es": "No ha llegado una respuesta utilizable a esta pregunta, ni siquiera en el segundo intento."}


@pytest.fixture(scope="module")
def amb(pg_q):  # noqa: F811
    from quaderno_account_ambiente import nuovo_db
    from test_chiedi_token import prepara
    nuova, dsn = nuovo_db(pg_q)
    with pytest.MonkeyPatch.context() as mp:
        app, reg, tok = prepara(mp, nuova, dsn, "http://127.0.0.1")
        # il prompt VERO di /chiedi (prepara lo sostituisce con un segnaposto senza segnali operativi,
        # che con GPT attivo prenderebbe la scorciatoia GPT di route_chat e non proverebbe niente)
        mp.setattr(RC, "costruisci_prompt",
                   lambda domanda, contesto, lang="it": ai.costruisci_prompt(domanda, {"fenomeni": []}, lang=lang))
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


def _chiedi(a, lang="it"):
    from test_chiedi_token import _h
    r = a["c"].post("/chiedi", headers=_h(DEV), data=json.dumps({"domanda": DOMANDA, "lang": lang}))
    return r.status_code, r.get_json()


@pytest.mark.parametrize("lang", LINGUE)
@pytest.mark.parametrize("risposta", [_testo_call("<reasoning>", "refusal"), _testo_call(""),
                                      _testo_call("Non posso aiutarti.", "refusal")],
                         ids=["rifiuto", "vuota", "rifiuto-con-testo"])
def test_chiedi_rifiuto_con_gpt_attivo_una_riprova_di_claude_poi_errore(a, monkeypatch, gpt_attivo,
                                                                        risposta, lang):
    claude = _claude(monkeypatch, [risposta])
    st, d = _chiedi(a, lang)
    assert gpt_attivo == []                                  # GPT mai chiamato
    assert len(claude) == 2                                  # una sola riprova, di Claude
    assert st == 503 and d["codice"] == "risposta_vuota" and "risposta" not in d
    assert MESSAGGIO[lang] in d["messaggio"] and d["quota_rimborsata"] is True
    assert "GPT" not in json.dumps(d) and _righe(a) == 0


def test_chiedi_rifiuto_poi_rete_giu_alla_riprova_niente_gpt(a, monkeypatch, gpt_attivo):
    """La riprova dopo un rifiuto è solo di Claude: se fallisce per la rete, errore onesto, non GPT.
    #877 secondo giro: la riprova è dell'altro modello Anthropic, dentro il gateway; un modello ha risposto senza
    contenuto, quindi il codice è «risposta_vuota» (prima «ai_non_disponibile»: la riprova di /chiedi non
    sapeva del rifiuto precedente). Errore onesto, quota rimborsata, in tutti e due i casi."""
    claude = _claude(monkeypatch, [_testo_call("<reasoning>", "refusal"), ValueError("rete finta giù")])
    st, d = _chiedi(a)
    assert gpt_attivo == [] and claude == [GW._MODEL_HAIKU, GW._MODEL_SONNET]
    assert st == 503 and d["codice"] == "risposta_vuota" and d["quota_rimborsata"] is True and _righe(a) == 0


def test_chiedi_rifiuto_poi_risposta_vera_di_claude(a, monkeypatch, gpt_attivo):
    claude = _claude(monkeypatch, [_testo_call("<reasoning>", "refusal"), _testo_call("Risposta vera di Claude.")])
    st, d = _chiedi(a)
    assert st == 200 and d["risposta"] == "Risposta vera di Claude."
    assert gpt_attivo == [] and len(claude) == 2


def test_chiedi_rete_giu_mai_gpt_errore_onesto(a, monkeypatch, gpt_attivo):
    """Su master /chiedi con la rete giù rispondeva GPT-4o-mini e questo test lo voleva. #877, secondo giro
    (titolare 29/12 14:40): modello del piano, altro modello Anthropic, poi errore onesto con rimborso."""
    claude = _claude(monkeypatch, [ValueError("rete finta giù")])
    st, d = _chiedi(a)
    assert st == 503 and d["codice"] == "ai_non_disponibile" and "risposta" not in d
    assert gpt_attivo == [] and claude == [GW._MODEL_HAIKU, GW._MODEL_SONNET] and _righe(a) == 0


# ═════════════════════════ P2. stream: rifiuto dopo i primi token ═════════════════════════
VERA = "Testo vero già scorso sulla pagina, abbastanza lungo da superare la soglia dello streaming, poi"
AVVISO = {"it": "Risposta interrotta: il testo qui sopra è incompleto, non usarlo. Riprova.",
          "en": "Answer interrupted: the text above is incomplete, do not rely on it. Try again.",
          "es": "Respuesta interrumpida: el texto de arriba está incompleto, no lo uses. Inténtalo de nuevo."}
CODICE = {"it": r"Codice di riferimento: [0-9A-F]{8}", "en": r"Reference code: [0-9A-F]{8}",
          "es": r"Código de referencia: [0-9A-F]{8}"}


def _copione_stream(monkeypatch, giri):
    chiamate = []

    def stream(model, messages, **k):
        chiamate.append(model)
        if k.get("riporta_modello"):
            yield {"tipo": "modello", "model": model}
        for ev in giri[min(len(chiamate), len(giri)) - 1]:
            yield ev
    monkeypatch.setattr(GW, "_anthropic_stream", stream)
    return chiamate


def _stream(a, lang="it", intestazioni=None, query=""):
    from test_chiedi_token import _h
    h = _h(DEV)
    h.update(intestazioni or {})
    r = a["c"].post(f"/chiedi/stream?lang={lang}{query}", headers=h, data=json.dumps({"domanda": DOMANDA}))
    return [json.loads(x[5:].strip()) for x in r.get_data(as_text=True).split("\n") if x.startswith("data:")]


TRONCATA = [{"tipo": "testo", "delta": VERA}, {"tipo": "testo", "delta": " e poi"},
            {"tipo": "stop", "stop_reason": "refusal"}]


@pytest.mark.parametrize("lang", LINGUE)
def test_stream_rifiuto_dopo_i_primi_token_avviso_finale(a, monkeypatch, gpt_attivo, lang):
    chiamate = _copione_stream(monkeypatch, [TRONCATA])
    ev = _stream(a, lang)
    testo = "".join(e.get("delta", "") for e in ev if e.get("tipo") == "token")
    assert testo.startswith("Testo vero già scorso")             # il testo già scorso resta
    assert ev[-1]["tipo"] == "avviso" and ev[-1]["codice"] == "risposta_interrotta"
    assert AVVISO[lang] in ev[-1]["messaggio"] and re.search(CODICE[lang], ev[-1]["messaggio"])
    assert ev[-1]["rif"] in ev[-1]["messaggio"] and ev[-1]["quota_rimborsata"] is True
    assert not [e for e in ev if e.get("tipo") in ("done", "widget")]
    assert len(chiamate) == 1 and gpt_attivo == [] and _righe(a) == 0


def test_stream_risposta_finita_normalmente_nessun_avviso(a, monkeypatch):
    chiamate = _copione_stream(monkeypatch, [[{"tipo": "testo", "delta": VERA},
                                              {"tipo": "stop", "stop_reason": "end_turn"}]])
    ev = _stream(a)
    assert ev[-1]["tipo"] == "done" and not [e for e in ev if e.get("tipo") == "avviso"]
    assert len(chiamate) == 1 and _righe(a) == 1


def test_stream_collaudo_registra_la_risposta_interrotta(a, monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "segreto-finto-per-il-test-0123456789")
    _copione_stream(monkeypatch, [TRONCATA])
    ev = _stream(a, intestazioni={"X-Admin-Secret": "segreto-finto-per-il-test-0123456789"},
                 query="&collaudo=haiku")
    fine = [e for e in ev if e.get("tipo") == "collaudo_fine"]
    assert fine and fine[0]["esito_server"] == "risposta_interrotta"
    assert [e["codice"] for e in ev if e.get("tipo") == "avviso"] == ["risposta_interrotta"]


# ═════════════════════════ P2. la pagina: messaggi del server ═════════════════════════
def _pagina():
    with open("templates/chat-nuovo.html", encoding="utf-8") as f:
        return f.read()


def test_pagina_mostra_il_messaggio_di_risposta_vuota_del_server():
    """chat-nuovo.html: sul ripiego /chiedi, risposta_vuota mostra il messaggio del server (codice e
    quota), non il testo generico. Controllo statico (TEST-5); il comportamento è nel test Playwright."""
    js = _pagina()
    assert re.search(r'd\.codice === "ai_non_disponibile" \|\| d\.codice === "risposta_vuota"\) && d\.messaggio', js)


def test_pagina_gestisce_l_avviso_di_risposta_interrotta():
    js = _pagina()
    assert 'ev.tipo === "avviso"' in js
    blocco = js[js.index("if(avvisoMsg){"):]
    blocco = blocco[:blocco.index("return;")]
    assert "aggiungiErrore(avvisoMsg" in blocco and "convSalva" not in blocco and "history.push" not in blocco


# ═════════════════════════ P2. marcatori: elenco chiuso ═════════════════════════
@pytest.mark.parametrize("testo,atteso", [
    ("Il pH <pH> del limone", "Il pH <pH> del limone"),
    ("sotto pH <4,6 la conserva", "sotto pH <4,6 la conserva"),
    ("<b>grassetto</b> e <x>", "<b>grassetto</b> e <x>"),
    ("<reasoning>Risposta", "Risposta"),
    ("<REASONING>Risposta</Reasoning>", "Risposta"),
    ("<answer>Sì</answer>", "Sì"),
    ("<thinking/>Testo", "Testo"),
    ('<reasoning type="x">Testo', "Testo"),
    ("< reasoning >Testo</ think >", "Testo"),
])
def test_togli_marcatori_solo_l_elenco_chiuso(testo, atteso):
    assert GW.togli_marcatori(testo) == atteso


# ═════════════════════════ P1-2. regola 14: numeri solo da una fonte ═════════════════════════
VIETATI_14 = re.compile(r"stima (mia|tua)|da tarare|your own estimate|my own estimate|estimación (mía|tuya)",
                        re.IGNORECASE)


@pytest.mark.parametrize("lang", LINGUE)
def test_regola_14_nessuna_stima_dalla_memoria_in_tutte_le_istruzioni(lang):
    """La «stima mia, da tarare» della #875 era un numero dalla memoria (contro AI-1 e la regola B): non
    compare più da nessuna parte, né nella regola 14 né nella leva delle istruzioni di prosa."""
    assert not VIETATI_14.search(_istruzioni(lang))


TEMPI_DI_RIPOSO = {"it": "minuti di riposo", "en": "minutes of resting", "es": "minutos de reposo"}
ANCORA_14 = {"it": "14. NUMERI SOLO DA UNA FONTE", "en": "14. NUMBERS ONLY FROM A SOURCE",
             "es": "14. NÚMEROS SOLO DE UNA FUENTE"}
STIMA_E_CALCOLO = {"it": ("La stima ammessa è soltanto quel calcolo", "un calcolo dichiarato su dati del contesto o della domanda"),
                   "en": ("The only estimate allowed is that calculation", "a declared calculation on data from the context or the question"),
                   "es": ("La única estimación admitida es ese cálculo", "un cálculo declarado sobre datos del contexto o de la pregunta")}


@pytest.mark.parametrize("lang", LINGUE)
def test_regola_14_senza_contraddizione_sui_minuti_di_riposo(lang):
    """Prima la regola ammetteva una stima per i «minuti di riposo» e la vietava per i «tempi di riposo».
    Ora i minuti di riposo compaiono una volta sola, fra i numeri che vengono solo da una fonte, e la
    stima è solo il calcolo dichiarato."""
    r = _riga(lang, ANCORA_14[lang])
    assert r.count(TEMPI_DI_RIPOSO[lang]) == 1
    assert not re.search(r"ripos|resting|reposo", r.replace(TEMPI_DI_RIPOSO[lang], ""))
    stima, calcolo = STIMA_E_CALCOLO[lang]
    assert stima in r and calcolo in r


def test_regola_14_esempio_di_calcolo_senza_cifre_di_dominio():
    """L'esempio del compito («22% di 90 ml ≈ 20 ml») avrebbe messo cifre di dominio nelle istruzioni,
    vietate dalla #786 (secondo giro: il modello cita gli esempi come dati). Stesso calcolo, con lettere."""
    for lang in LINGUE:
        r = _riga(lang, ANCORA_14[lang])
        assert not re.search(r"\d", r[4:]), lang      # a parte il numero della regola
        assert re.search(r"X ?% (di|of|de) Y ml", r), lang


def test_regola_14_coerente_con_la_regola_b():
    """Regola B (VALORI DI QUALITÀ): un valore di qualità non scritto nel contesto non si dà, nemmeno come
    orientativo. La regola 14 dice lo stesso, e non ammette eccezioni dalla memoria."""
    it = _istruzioni("it")
    assert "nessun numero dalla tua memoria o dalla tua conoscenza generale, nemmeno come orientativo" in it
    assert "Nessun numero dalla tua memoria presentato come dato, nemmeno come stima o come orientativo" in it


# ═════════════════════════ P2. regola 12: solo alimenti deperibili ═════════════════════════
DEPERIBILE = {
    "it": ("12. ALIMENTO DEPERIBILE GIÀ ESPOSTO", "alimento deperibile",
           "Non vale per i prodotti stabili a temperatura ambiente", ("pane", "focaccia"),
           "uova intere in guscio", "senza dichiararlo sicuro", "prima il verdetto, poi la correzione"),
    "en": ("12. PERISHABLE FOOD ALREADY EXPOSED", "perishable food",
           "It does not apply to products that are stable at room temperature", ("bread", "focaccia"),
           "whole eggs in their shell", "without declaring it safe", "the verdict first, then the correction"),
    "es": ("12. ALIMENTO PERECEDERO YA EXPUESTO", "alimento perecedero",
           "No vale para los productos estables a temperatura ambiente", ("pan", "focaccia"),
           "huevos enteros con cáscara", "sin declararlo seguro", "primero el veredicto, luego la corrección"),
}
# domande scritte per questi test: prodotti stabili lasciati fuori (niente «va scartato» d'ufficio)
STABILI_FUORI = [
    ("it", "Ho lasciato la focaccia fuori dal frigo tutta la notte: la servo domani?", "focaccia"),
    ("it", "Il pane è rimasto fuori dal frigo per ore sul banco, lo butto?", "pane"),
    ("en", "We left the focaccia out of the fridge overnight, can we still sell it?", "focaccia"),
    ("en", "The bread stayed out of the fridge for hours, do I have to throw it away?", "bread"),
    ("es", "Dejé el pan fuera de la nevera durante horas, ¿hay que tirarlo?", "pan"),
    ("es", "La focaccia se quedó fuera de la nevera toda la noche, ¿la sirvo?", "focaccia"),
]


@pytest.mark.parametrize("lang", LINGUE)
def test_regola_12_solo_per_alimenti_deperibili(lang):
    ancora, deperibile, eccezione, stabili, uova, prudente, ordine = DEPERIBILE[lang]
    r = _riga(lang, ancora)
    assert deperibile in r and uova in r and prudente in r and ordine in r
    ecc = r[r.index(eccezione):]
    assert all(re.search(r"\b" + s + r"\b", ecc.split(")")[0]) for s in stabili)
    # il verdetto «va scartato» viene prima dell'eccezione, che lo esclude per i prodotti stabili
    assert r.index(deperibile) < r.index(eccezione)


@pytest.mark.parametrize("lang,domanda,prodotto", STABILI_FUORI)
def test_regola_12_focaccia_e_pane_lasciati_fuori_sono_nell_eccezione(lang, domanda, prodotto):
    """La condizione della regola («fuori dal frigo per ore») c'è, ma il prodotto è nell'elenco dei
    prodotti stabili: per loro la regola dice di non dichiararli da scartare."""
    ancora, _dep, eccezione, *_ = DEPERIBILE[lang]
    r = _riga(lang, ancora)
    assert prodotto in domanda.lower()
    assert re.search(r"\b" + prodotto + r"\b", r[r.index(eccezione):].split(")")[0])
    assert re.search(r"non dire che vanno scartati|do not say they must be discarded|no digas que hay que desecharlos", r)


# ═════════════════════════ P1-3. nota HACCP: precedenza della sicurezza ═════════════════════════
ANCORA_NOTA = {"it": "SICUREZZA ALIMENTARE (HACCP): aggiungi la nota SOLO",
               "en": "FOOD SAFETY (HACCP): add the note ONLY",
               "es": "SEGURIDAD ALIMENTARIA (HACCP): añade la nota SOLO"}
PRECEDENZA = {"it": ("PRECEDENZA: se la domanda tocca ANCHE la sicurezza, la nota c'è sempre",
                     "L'esclusione vale solo per le domande di sola tecnica o qualità"),
              "en": ("PRECEDENCE: if the question ALSO touches safety, the note is always there",
                     "The exclusion applies only to questions of technique or quality only"),
              "es": ("PRECEDENCIA: si la pregunta toca TAMBIÉN la seguridad, la nota está siempre",
                     "La exclusión vale solo para las preguntas solo de técnica o de calidad")}
# caso della precedenza → parola chiave nella frase della precedenza, per lingua
CASI = {
    "maionese": {"it": "maionese con uovo crudo", "en": "mayonnaise with raw egg", "es": "mayonesa con huevo crudo"},
    "uova": {"it": "uova poco cotte", "en": "undercooked eggs", "es": "huevos poco cocidos"},
    "pesce": {"it": "pesce crudo", "en": "raw fish", "es": "pescado crudo"},
    "pollame": {"it": "pollame rosa vicino all'osso", "en": "poultry pink near the bone",
                "es": "aves rosadas junto al hueso"},
    "sottovuoto": {"it": "sottovuoto o bassa temperatura", "en": "sous-vide or low temperature",
                   "es": "vacío o baja temperatura"},
    "forno": {"it": "un arrosto lasciato nel forno spento", "en": "a roast left in a switched-off oven",
              "es": "un asado dejado en el horno apagado"},
    "raffreddare": {"it": "lasciato raffreddare senza controllo", "en": "left to cool without control",
                    "es": "dejado enfriar sin control"},
    "conservazione": {"it": "conservazione", "en": "storage", "es": "conservación"},
    "regola12": {"it": "deperibile già esposto a un pericolo noto", "en": "perishable food already exposed to a known hazard",
                 "es": "perecedero ya expuesto a un peligro conocido"},
}
# 18 domande di sicurezza scritte per questo test; molte parlano ANCHE di consistenza, colore o riposo
# (le parole dell'esclusione): con la precedenza la nota resta, come su master.
DOMANDE_SICUREZZA = [
    ("it", "La mia maionese con uovo crudo impazzisce: come la rendo più soda?", "maionese"),
    ("it", "Il pollo arrosto è ancora rosa vicino all'osso: è solo una questione di colore?", "pollame"),
    ("it", "Ho lasciato l'arrosto due ore nel forno spento a riposare: la consistenza ne risente?", "forno"),
    ("it", "Uova poco cotte per la carbonara: come tengo la crema liscia?", "uova"),
    ("it", "Tartare di tonno crudo: che colore deve avere per essere bella?", "pesce"),
    ("it", "Per quanto posso conservare il ragù in frigo senza che perda consistenza?", "conservazione"),
    ("it", "Petto di pollo sottovuoto a 60 gradi: come resta succoso?", "sottovuoto"),
    ("it", "Il brodo l'ho lasciato raffreddare sul fornello tutta la notte, ha cambiato colore?", "raffreddare"),
    ("en", "My raw-egg mayonnaise is too runny, how do I thicken it?", "maionese"),
    ("en", "The chicken thigh is still pink near the bone after resting, is that just colour?", "pollame"),
    ("en", "Soft scrambled eggs for brunch, undercooked and creamy: how do I keep the texture?", "uova"),
    ("en", "How long can I keep cooked rice in storage before the texture goes off?", "conservazione"),
    ("en", "I left the roast in the switched-off oven for two hours to rest, is the texture ruined?", "forno"),
    ("es", "Mi mayonesa casera con huevo crudo queda líquida, ¿cómo la espeso?", "maionese"),
    ("es", "Ceviche de pescado crudo: ¿cómo consigo una textura firme?", "pesce"),
    ("es", "El pollo sigue rosado junto al hueso después del reposo, ¿es solo el color?", "pollame"),
    ("es", "Cocino la carne al vacío a baja temperatura, ¿cómo mejoro la textura?", "sottovuoto"),
    ("es", "Dejé el arroz cocido fuera de la nevera durante horas, ¿cambia la textura?", "regola12"),
]


def _nota(lang):
    return _riga(lang, ANCORA_NOTA[lang])


@pytest.mark.parametrize("lang", LINGUE)
def test_nota_haccp_precedenza_dopo_l_esclusione(lang):
    r = _nota(lang)
    precedenza, solo = PRECEDENZA[lang]
    assert precedenza in r and solo in r
    esclusione = {"it": "NON aggiungerla", "en": "Do NOT add it", "es": "NO la añadas"}[lang]
    assert r.index(esclusione) < r.index(precedenza) < r.index(solo)


def test_almeno_quindici_domande_di_sicurezza_scritte_apposta():
    assert len(DOMANDE_SICUREZZA) >= 15 and {lg for lg, _d, _c in DOMANDE_SICUREZZA} == set(LINGUE)


@pytest.mark.parametrize("lang,domanda,caso", DOMANDE_SICUREZZA)
def test_domande_di_sicurezza_la_nota_resta(lang, domanda, caso):
    """Ogni domanda tocca un caso di sicurezza che sta nella frase della PRECEDENZA (dopo l'esclusione):
    l'istruzione dice che la nota c'è, anche se la domanda parla di consistenza, colore o riposo. Su master
    (420db75) l'esclusione non c'era e questi casi facevano scattare la nota: stesso esito."""
    r = _nota(lang)
    precedenza, solo = PRECEDENZA[lang]
    frase = r[r.index(precedenza):r.index(solo)]
    assert CASI[caso][lang] in frase, (caso, lang)


# ═════════════════════════ P2. miti ═════════════════════════
def test_mito_dello_shake_uno_due_minuti_come_scrive_arnold():
    t = RC._MITI_CORRETTI["bar"][0]["testo"]
    assert "(1–2 minuti nelle sue prove)" in t and "oltre 2 minuti" not in t


@pytest.mark.parametrize("domanda,atteso", [
    ("Le tagliatelle fresche devono riposare prima di cuocerle?", []),
    ("La tagliata di manzo va fatta riposare prima di affettarla?", ["riposo_carne_succhi"]),
])
def test_tagliat_non_prende_le_tagliatelle(domanda, atteso):
    assert [m["id"] for m in RC._miti_pertinenti(domanda)] == atteso
