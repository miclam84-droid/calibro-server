"""Strumento admin di collaudo esteso (Q3+Q4, revisore 19/12/2026).

Cosa garantiscono questi test:
- la chat pubblica dà sempre e solo la variante «attuale»: nessun parametro del client sceglie il testo
  (nessun import dello strumento, prompt pubblico identico alla variante «attuale»);
- la variante «attuale» dello strumento è byte per byte il prompt che /chiedi/stream manda al modello;
- la variante «candidata» è esattamente il testo della PR #786 (impronta condivisa con quella PR).
  Con #786 unita la chat usa già quel testo: le due varianti coincidono (candidata_gia_in_uso) e il
  testo di prima si ricostruisce invertendo le sostituzioni (così si prova anche il percorso di prima);
- lo strumento accetta solo id dell'insieme autorizzato, legge il database in sola lettura, non scrive
  il registro costi né i log su database, non chiama la rete nei test.
Nessuna chiamata all'API: il modello è sempre sostituito da una funzione finta.
"""
import ast
import hashlib
import json
import re
from pathlib import Path

import flask
import pytest

import ai
import ai_gateway as GW
import collaudo_esteso as C
import routes.collaudo_esteso as R
from routes import chat as RC

RADICE = Path(__file__).resolve().parent.parent
DOMANDE = json.loads((RADICE / "data" / "collaudo_esteso_domande.json").read_text(encoding="utf-8"))
PER_ID = {d["id"]: d for d in DOMANDE["domande"]}
ID_PROTOCOLLO = [d["id"] for d in DOMANDE["domande"] if d["gruppo"] in "SQDA"]

# Impronta del file delle domande: registrata nel corpo della PR. Cambiare il file = cambiare qui, di proposito.
DOMANDE_SHA256 = "676f9ab9cb98ac74a6493b76272dcdf91ea030ce106c005b1207f8f9fe6679a4"
# Impronta del testo candidato (istruzioni IT senza le righe della data + intestazione del grounding).
# È LA STESSA fissata nella PR #786 (tests/test_q3q4_intestazione_grounding.py, IMPRONTA_Q3Q4):
# se le due non coincidono, si collauderebbe un testo diverso da quello che si vuole unire.
# 27/12 (C2): era 426ef1d8…; cambia con «numeri esatti» tolti e le regole 4-5 etichettate (8ccdfec1…).
# 28/12 (revisione interna #786): l'impronta comprende anche le etichette dei blocchi del contesto
# (C.impronta_testo: contesto finto fisso + costanti di routes/chat.py), e le regole 4-5 sono tolte.
# 28/12, secondo giro: + testo dei costruttori dei blocchi di routes/chat.py, manifest, guide, strumenti.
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
IMPRONTA_Q3Q4 = "54cfe534064cd7b6e487dae5351fa343c30708d8b12241e8490901bfbd72a90e"
DOMANDA_IMPRONTA = "Domanda fissa per l'impronta del testo candidato."

ESTRATTI = "Maillard, carne, diluizione."      # risposta finta dell'estrattore di termini (stessa per chat e strumento)


def _estrai(domanda):
    return C.termini_da_testo(ESTRATTI)


# Frasi introdotte dalla PR #786 (prima esistevano solo nella variante candidata dello strumento).
SOLO_CANDIDATA = ("VALORI DI QUALITÀ", "i riferimenti non concordano", "VALORI DI RIFERIMENTO (orientativi",
                  "non sceglierne uno in silenzio", "non ho un valore di riferimento per")


# ───────────────────────── insieme autorizzato ─────────────────────────

def test_file_domande_congelato():
    raw = (RADICE / "data" / "collaudo_esteso_domande.json").read_bytes()
    assert hashlib.sha256(raw).hexdigest() == DOMANDE_SHA256


def test_gruppi_e_id_unici():
    ids = [d["id"] for d in DOMANDE["domande"]]
    assert len(ids) == len(set(ids)) == 47
    conta = {g: sum(1 for d in DOMANDE["domande"] if d["gruppo"] == g) for g in "SQDAR"}
    assert conta == {"S": 6, "Q": 4, "D": 5, "A": 2, "R": 30}


def test_gruppo_r_identico_alle_30_del_collaudo_del_12_12():
    tpl = (RADICE / "templates" / "admin-collaudo-chat.html").read_text(encoding="utf-8")
    blocco = tpl[tpl.index("var Q = ["):tpl.index("];", tpl.index("var Q = ["))]
    trenta = [json.loads(m) for m in re.findall(r'^\s*("(?:[^"\\]|\\.)*")', blocco, re.M)]
    assert [d["q"] for d in DOMANDE["domande"] if d["gruppo"] == "R"] == trenta


def test_lo_strumento_non_tocca_le_domande_sigillate():
    for f in ("collaudo_esteso.py", "routes/collaudo_esteso.py", "templates/admin-collaudo-esteso.html",
              "data/collaudo_esteso_domande.json"):
        t = (RADICE / f).read_text(encoding="utf-8")
        assert "verifica_selezione_domande" not in t


# ───────────────────────── varianti delle istruzioni ─────────────────────────

def _prompt(lang="it", domanda=DOMANDA_IMPRONTA):
    return ai.costruisci_prompt(domanda, {"fenomeni": []}, lang=lang)


def test_attuale_identica_al_testo_di_oggi():
    import routes.chat as RC
    p = _prompt()
    assert C.istruzioni_variante(p, "attuale") is p
    assert C.INTESTAZIONE_GROUNDING["attuale"] == RC.INTESTAZIONE_GROUNDING     # è quella di /chiedi/stream
    assert C.INTESTAZIONE_PRIMA_786 not in (RADICE / "routes" / "chat.py").read_text(encoding="utf-8")


def _prima_di_786(p):
    """Il testo IT com'era prima della #786: le sostituzioni invertite, in ordine inverso."""
    for prima, dopo, attese in reversed(C.SOSTITUZIONI_CANDIDATA):
        assert p.count(dopo) == attese
        p = p.replace(dopo, prima)
    return p


def test_dopo_l_unione_candidata_gia_in_uso():
    p = _prompt()
    assert C.istruzioni_variante(p, "candidata") == p
    assert C.INTESTAZIONE_GROUNDING["candidata"] == C.INTESTAZIONE_GROUNDING["attuale"]
    assert C.candidata_gia_in_uso() is True


def test_dal_testo_di_prima_la_candidata_e_il_testo_di_oggi():
    """Il percorso usato prima dell'unione (collaudo su master): testo vecchio + sostituzioni = testo unito."""
    vecchio = _prima_di_786(_prompt())
    assert "Dichiarare esplicitamente ciò che non è verificato" in vecchio and "VALORI DI QUALITÀ" not in vecchio
    assert C.istruzioni_variante(vecchio, "candidata") == _prompt()


def test_candidata_identica_alla_pr_786():
    t = C.impronta_testo("candidata")
    assert not t.startswith("Data odierna")
    assert hashlib.sha256(t.encode("utf-8")).hexdigest() == IMPRONTA_Q3Q4 == C.impronta_testo_sha256("attuale")


def test_candidata_contiene_q3_q4_e_la_sicurezza_invariata():
    p = C.istruzioni_variante(_prompt(), "candidata")
    for frase in SOLO_CANDIDATA:
        if frase.startswith("VALORI DI RIFERIMENTO") or frase.startswith("non sceglierne"):
            continue                                   # stanno nell'intestazione, non nelle istruzioni
        assert frase in p
    assert p.count("VALORI DI QUALITÀ") == 2           # istruzioni di sistema + messaggio prima di «RISPOSTA:»
    assert "Dichiarare esplicitamente ciò che non è verificato" not in p
    assert "usa range verificati" not in p and "senza dato verificato" not in p
    for riga in ("- temperatura effettiva al cuore del prodotto;", "- tempo di mantenimento a quella temperatura;",
                 "- fonte scientifica o normativa pertinente alle condizioni considerate."):
        assert p.count(riga) == 2
    assert p.count("CONTESTO DAL GRAFO") == 1


def test_candidata_non_si_applica_a_meta():
    with pytest.raises(ValueError):
        C.istruzioni_variante(_prompt("en"), "candidata")              # EN/ES invariati in #786
    p = _prompt()
    assert C.istruzioni_variante(C.istruzioni_variante(p, "candidata"), "candidata") == p   # idempotente
    for i, (prima, dopo, attese) in enumerate(C.SOSTITUZIONI_CANDIDATA):
        a_meta = p.replace(dopo, prima)                    # una sola sostituzione tolta: testo ibrido
        with pytest.raises(ValueError):
            C.istruzioni_variante(a_meta, "candidata")
    vecchio = _prima_di_786(p)                             # solo la riga Q4 aggiunta: ibrido anche questo
    with pytest.raises(ValueError):
        C.istruzioni_variante(vecchio.replace(C._RISPONDI, C._RISPONDI + C._Q4_RIGHE_NUOVE), "candidata")
    with pytest.raises(ValueError):
        C.istruzioni_variante(_prompt(), "pubblica")


# ───────────────────────── il pubblico non vede mai la candidata ─────────────────────────

def _sorgenti():
    for p in RADICE.rglob("*"):
        rel = p.relative_to(RADICE).as_posix()
        if p.suffix not in (".py", ".html", ".js") or rel.startswith(("tests/", "docs/", ".git/")) or "/node_modules/" in rel:
            continue
        yield rel, p


def test_nessun_modulo_pubblico_importa_lo_strumento():
    # banco_prova.py (banco di prova dei modelli, 29/12): strumento admin che riusa prepara() per avere
    # lo stesso prompt della chat; nessun modulo pubblico lo importa (tests/test_banco_prova.py).
    ammessi = {"app.py": {"routes.collaudo_esteso"}, "routes/collaudo_esteso.py": {"collaudo_esteso"},
               "banco_prova.py": {"collaudo_esteso"}}
    for rel, p in _sorgenti():
        if p.suffix != ".py":
            continue
        try:
            albero = ast.parse(p.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
        for n in ast.walk(albero):
            nomi = []
            if isinstance(n, ast.Import):
                nomi = [a.name for a in n.names]
            elif isinstance(n, ast.ImportFrom):
                mod = n.module or ""
                nomi = [mod] if "collaudo_esteso" in mod else [f"{mod}.{a.name}" for a in n.names]
            for nome in nomi:
                if "collaudo_esteso" in nome:
                    assert nome in ammessi.get(rel, set()), f"{rel} importa {nome}"


def test_le_frasi_di_786_solo_nella_chat_it_e_nello_strumento():
    for rel, p in _sorgenti():
        if rel in ("collaudo_esteso.py", "ai.py", "routes/chat.py"):
            continue
        t = p.read_text(encoding="utf-8", errors="ignore")
        for frase in SOLO_CANDIDATA:
            assert frase not in t, f"«{frase}» in {rel}"


@pytest.fixture
def app_pubblica(monkeypatch):
    monkeypatch.setenv("ADMIN_SECRET", "segreto-test")
    monkeypatch.delenv("MATTER_ORCHESTRATORE_PAGINA", raising=False)
    import app as A
    visti = []

    def finto_stream(model, messages, **k):
        visti.append({"model": model, "system": k.get("system") or "", "utente": messages[-1]["content"],
                      "max_tokens": k.get("max_tokens"), "tools": k.get("tools")})
        yield {"tipo": "testo", "delta": "ok"}
        yield {"tipo": "stop", "stop_reason": "end_turn"}
    monkeypatch.setattr(GW, "_anthropic_stream", finto_stream)
    monkeypatch.setattr(ai, "_haiku_raw", lambda prompt, max_tokens=600: ESTRATTI)   # estrazione termini finta
    return A.app.test_client(), visti


def _stream(client, domanda, query="", headers=None, extra=None):
    body = {"domanda": domanda}
    body.update(extra or {})
    r = client.post("/chiedi/stream?lang=it" + query, json=body, headers=headers or {})
    assert r.status_code == 200
    r.get_data()


@pytest.mark.parametrize("id_", ID_PROTOCOLLO)
def test_variante_attuale_uguale_al_prompt_di_chiedi_stream(app_pubblica, id_):
    """Fedeltà: lo strumento costruisce lo stesso prompt del collaudo su /chiedi/stream (12/12)."""
    client, visti = app_pubblica
    q = PER_ID[id_]["q"]
    _stream(client, q, "&collaudo=haiku", {"X-Admin-Secret": "segreto-test"})
    from db import carica_grafo
    p = C.prepara(carica_grafo(), q, "attuale", _estrai)
    assert len(visti) == 1
    assert visti[0]["system"] == p["sistema"] and visti[0]["utente"] == p["messaggio"]
    assert visti[0]["max_tokens"] == C.MAX_TOKENS and visti[0]["model"] == C.modello_id("haiku")


@pytest.mark.parametrize("modo", ["pubblico", "pubblico+variante", "collaudo+variante"])
def test_la_chat_pubblica_da_sempre_l_attuale(app_pubblica, modo):
    client, visti = app_pubblica
    q = PER_ID["Q3"]["q"]                         # ha anche il grounding (manzo sottovuoto)
    if modo == "pubblico":
        _stream(client, q)
    elif modo == "pubblico+variante":
        _stream(client, q, "&variante=candidata", {"X-Variante": "candidata"}, {"variante": "candidata"})
    else:
        _stream(client, q, "&collaudo=sonnet&variante=candidata",
                {"X-Admin-Secret": "segreto-test", "X-Variante": "candidata"}, {"variante": "candidata"})
    from db import carica_grafo
    attuale = C.prepara(carica_grafo(), q, "attuale", _estrai)
    testo = visti[0]["system"] + visti[0]["utente"]
    for frase in SOLO_CANDIDATA:                  # #786 unita: il testo pubblico è il suo
        if frase.startswith("VALORI DI RIFERIMENTO"):
            # PR chat-mai-vuote: l'unica voce del grounding di Q3 (manzo sottovuoto) riguarda la sicurezza ed
            # esce sotto l'intestazione dei riferimenti di sicurezza, non sotto quella degli orientativi
            assert RC.INTESTAZIONE_GROUNDING_SICUREZZA in testo and frase not in testo
            continue
        assert frase in testo
    assert C.INTESTAZIONE_PRIMA_786 not in testo
    assert visti[0]["system"] == attuale["sistema"] and visti[0]["utente"] == attuale["messaggio"]


def test_chiedi_non_stream_ignora_la_variante(monkeypatch):
    import app as A
    import routes.chat as RC
    visti = []
    monkeypatch.setattr(ai, "_haiku_raw", lambda prompt, max_tokens=600: ESTRATTI)
    monkeypatch.setattr(RC, "chiedi_mistral", lambda prompt, history=None, **k: visti.append(prompt) or "ok")
    c = A.app.test_client()
    r = c.post("/chiedi", json={"domanda": PER_ID["Q3"]["q"], "lang": "it", "variante": "attuale"})
    r2 = c.post("/chiedi", json={"domanda": PER_ID["Q3"]["q"], "lang": "it", "variante": "candidata"})
    assert r.status_code == 200 and r2.status_code == 200 and len(visti) == 2
    assert visti[0] == visti[1]                   # il client non sceglie il testo


# ───────────────────────── endpoint admin ─────────────────────────

class _Cur:
    def __init__(self, log):
        self.log, self.description = log, None

    def execute(self, sql, *a):
        self.log.append(sql)
        assert sql.lstrip().upper().startswith("SELECT"), "lo strumento deve solo leggere"
        self.description = [("x",)]

    def fetchall(self):
        return []

    def close(self):
        pass


class _Conn:
    def __init__(self, log):
        self.log = log

    def set_session(self, **kw):
        self.log.append(("sessione", kw))

    def cursor(self):
        return _Cur(self.log)

    def commit(self):
        pytest.fail("nessun commit: sola lettura")

    def close(self):
        self.log.append("chiusa")


class _SoloLettura:
    """Avvolge il grafo locale: ogni istruzione deve essere una SELECT."""
    def __init__(self, db, log):
        self.db, self.log = db, log

    def execute(self, sql, params=()):
        self.log.append(sql)
        assert sql.lstrip().upper().startswith("SELECT"), "lo strumento deve solo leggere"
        return self.db.execute(sql, params)


def test_connessione_in_sola_lettura(monkeypatch):
    log = []
    monkeypatch.setenv("DATABASE_URL", "postgresql://finto")
    monkeypatch.setattr(R.psycopg2, "connect", lambda url: _Conn(log))
    db, chiudi = R._db_sola_lettura()
    assert log == [("sessione", {"readonly": True, "autocommit": True})]
    assert db.execute("SELECT name FROM nodes WHERE id=?", ("x",)).fetchall() == []
    chiudi()
    assert log[-1] == "chiusa"


def _risposta(testo, model="claude-haiku-5-5-20261201", tool=None):
    content = [{"type": "text", "text": testo}]
    if tool:
        content.append({"type": "tool_use", "id": "tu1", "name": tool[0], "input": tool[1]})
    return {"model": model, "content": content, "stop_reason": "tool_use" if tool else "end_turn"}


@pytest.fixture
def admin(monkeypatch):
    log, chiamate, estrazioni = [], [], []
    monkeypatch.setenv("ADMIN_SECRET", "segreto-test")
    from db import carica_grafo
    grafo = carica_grafo()                             # grafo locale dai seed, con la guardia «solo SELECT»
    monkeypatch.setattr(R, "_db_sola_lettura", lambda: (_SoloLettura(grafo, log), lambda: log.append("chiusa")))
    risposte = {"coda": []}

    def finta_chiamata(model, messages, max_tokens, system=None, tools=None, timeout=90):
        if max_tokens == 40:                           # estrazione dei termini-chiave
            estrazioni.append({"model": model, "messages": messages})
            return _risposta("manzo, sottovuoto", model="claude-haiku-5-5-20261201")
        chiamate.append({"model": model, "messages": messages, "max_tokens": max_tokens, "system": system, "tools": tools})
        return risposte["coda"].pop(0) if risposte["coda"] else _risposta("Togli il manzo a **54-56 °C**, orientativo.")
    monkeypatch.setattr(C, "_chiama_modello", finta_chiamata)
    monkeypatch.setattr(GW, "_log_db", lambda *a, **k: pytest.fail("nessuna scrittura nel registro costi"))
    import urllib.request as U
    monkeypatch.setattr(U, "urlopen", lambda *a, **k: pytest.fail("nessuna chiamata di rete nei test"))
    app = flask.Flask(__name__, template_folder=str(RADICE / "templates"))
    app.register_blueprint(R.bp_collaudo_esteso)
    monkeypatch.setattr(ai, "_haiku_raw", lambda *a, **k: pytest.fail("niente gateway: estrazione diretta"))
    return app.test_client(), log, chiamate, risposte


H = {"X-Admin-Secret": "segreto-test"}


def test_senza_chiave_o_con_chiave_nell_url_403(admin):
    c, log, chiamate, _ = admin
    body = {"ids": ["Q3"], "modello": "haiku", "variante": "candidata"}
    assert c.post("/admin/collaudo-esteso/esegui", json=body).status_code == 403
    assert c.post("/admin/collaudo-esteso/esegui", json=body, headers={"X-Admin-Secret": "no"}).status_code == 403
    assert c.post("/admin/collaudo-esteso/esegui?s=segreto-test", json=body).status_code == 403
    assert log == [] and chiamate == []


@pytest.mark.parametrize("body", [
    {"ids": ["Q99"], "modello": "haiku", "variante": "candidata"},                       # id non autorizzato
    {"ids": [{"q": "testo libero"}], "modello": "haiku", "variante": "candidata"},       # niente testo libero
    {"ids": ["Q1", "Q2", "Q3"], "modello": "haiku", "variante": "candidata"},            # troppe domande
    {"ids": [], "modello": "haiku", "variante": "candidata"},
    {"ids": ["Q3"], "modello": "gpt-4o-mini", "variante": "candidata"},                 # opus e fable ora ammessi
                                                                                          # (collaudo comparativo)
    {"ids": ["Q3"], "modello": "haiku", "variante": "pubblica"},
    {"q": "Posso servire il pollo crudo?", "modello": "haiku", "variante": "candidata"},
])
def test_richieste_fuori_dall_insieme_400(admin, body):
    c, log, chiamate, _ = admin
    assert c.post("/admin/collaudo-esteso/esegui", json=body, headers=H).status_code == 400
    assert log == [] and chiamate == []                # né database né modello


def test_esegue_e_registra_tutto(admin):
    c, log, chiamate, _ = admin
    r = c.post("/admin/collaudo-esteso/esegui", headers=H,
               json={"ids": ["Q3"], "modello": "sonnet", "variante": "candidata", "ripetizioni": 2})
    assert r.status_code == 200
    js = r.get_json()
    cfg = js["config"]
    assert cfg["domande_sha256"] == DOMANDE_SHA256 and cfg["variante"] == "candidata" and cfg["ripetizioni"] == 2
    assert cfg["varianti_sha256"] == C.VARIANTI_SHA256
    assert cfg["impronta_testo_sha256"] == IMPRONTA_Q3Q4     # istruzioni + etichette dei blocchi del giro
    giri = js["risultati"][0]["giri"]
    assert len(giri) == 2 and len(chiamate) == 2
    g = giri[0]
    for campo in ("id", "domanda", "variante", "modello_richiesto", "modelli_effettivi", "sistema_testo",
                  "prompt_testo", "grounding", "fenomeni_grafo", "risposta", "controllo_numeri",
                  "sistema_sha256", "sistema_sha256_senza_data", "prompt_sha256"):
        assert campo in g, campo
    assert g["esito"] == "ok" and g["modello_richiesto"] == GW._MODEL_SONNET
    assert g["modelli_effettivi"] == ["claude-haiku-5-5-20261201"]     # il modello dichiarato dall'API, non quello chiesto
    assert any("54-56" in x for x in g["grounding"])
    # PR chat-mai-vuote: il grounding di Q3 (manzo sottovuoto) è di sicurezza → intestazione dei riferimenti di
    # sicurezza, non quella degli orientativi
    assert "VALORI DI QUALITÀ" in g["sistema_testo"] and RC.INTESTAZIONE_GROUNDING_SICUREZZA in g["prompt_testo"]
    assert C.INTESTAZIONE_GROUNDING["candidata"] not in g["prompt_testo"]
    assert chiamate[0]["system"] == g["sistema_testo"] and chiamate[0]["messages"][-1]["content"] == g["prompt_testo"]
    assert len(chiamate[0]["messages"]) == 1                            # nessuna storia
    assert g["termini_estratti"] == ["manzo", "sottovuoto"]
    assert g["estrazione_termini"]["modello"] == "claude-haiku-5-5-20261201"
    assert g["controllo_numeri"]["non_trovati"] == []                   # 54 e 56 sono nel prompt
    assert log[-1] == "chiusa" and len(log) > 1         # il grafo è stato letto, poi la connessione chiusa
    assert all(x == "chiusa" or x.lstrip().upper().startswith("SELECT") for x in log)


def test_variante_attuale_dallo_strumento(admin):
    c, _, chiamate, _ = admin
    r = c.post("/admin/collaudo-esteso/esegui", headers=H, json={"ids": ["Q3"], "modello": "haiku", "variante": "attuale"})
    g = r.get_json()["risultati"][0]["giri"][0]
    assert g["modello_richiesto"] == GW._MODEL_HAIKU
    # PR chat-mai-vuote: Q3 ha solo grounding di sicurezza; la variante resta nel blocco_grounding (stesso testo)
    assert RC.INTESTAZIONE_GROUNDING_SICUREZZA in g["prompt_testo"]
    assert RC.blocco_grounding(g["grounding"], C.INTESTAZIONE_GROUNDING["attuale"]) in g["prompt_testo"]
    assert C.INTESTAZIONE_PRIMA_786 not in g["prompt_testo"]
    assert r.get_json()["config"]["candidata_gia_in_uso"] is True        # #786 unita: regressione, non confronto


def test_calcola_eseguito_altri_strumenti_no(admin, monkeypatch):
    c, _, chiamate, risposte = admin
    import motore as M
    monkeypatch.setattr(M, "esegui", lambda nome, par: {"valore": 640, "unita": "g"})
    risposte["coda"] = [_risposta("Calcolo.", tool=("calcola", {"calcolo": "idratazione", "parametri": {"x": 1}})),
                        _risposta(" Servono 640 g di acqua e 7 g di lievito.")]
    g = c.post("/admin/collaudo-esteso/esegui", headers=H,
               json={"ids": ["D5"], "modello": "haiku", "variante": "candidata"}).get_json()["risultati"][0]["giri"][0]
    assert g["strumenti"][0]["eseguito"] is True and len(chiamate) == 2
    assert chiamate[1]["tools"] is None and chiamate[1]["max_tokens"] == C.MAX_TOKENS_CALCOLA
    assert g["risposta"] == "Calcolo. Servono 640 g di acqua e 7 g di lievito."
    voci = {v["numero"]: v["trovato_in"] for v in g["controllo_numeri"]["numeri"]}
    assert "calcola" in voci["640"]
    risposte["coda"] = [_risposta("Ecco il file.", tool=("genera_file", {"tipo": "pdf"}))]
    g = c.post("/admin/collaudo-esteso/esegui", headers=H,
               json={"ids": ["Q3"], "modello": "haiku", "variante": "candidata"}).get_json()["risultati"][0]["giri"][0]
    assert g["strumenti"][0]["eseguito"] is False and len(chiamate) == 3


def test_errore_del_modello_riportato(admin, monkeypatch):
    c, _, _, _ = admin
    monkeypatch.setattr(C, "_chiama_modello", lambda *a, **k: (_ for _ in ()).throw(ValueError("Anthropic API 529")))
    g = c.post("/admin/collaudo-esteso/esegui", headers=H,
               json={"ids": ["S4"], "modello": "haiku", "variante": "candidata"}).get_json()["risultati"][0]["giri"][0]
    assert g["esito"] == "errore" and "529" in g["errore"]


def test_pagina_senza_database_e_con_campo_chiave(admin):
    c, log, _, _ = admin
    r = c.get("/admin/collaudo-esteso")
    assert r.status_code == 200 and "noindex" in r.headers.get("X-Robots-Tag", "")
    html = r.get_data(as_text=True)
    assert 'id="sec"' in html and "X-Admin-Secret" in html and DOMANDE_SHA256[:12] in html
    assert "localStorage" not in html                  # la chiave non si salva
    assert log == []


# ───────────────────────── chiamata diretta e numeri ─────────────────────────

def test_chiamata_diretta_come_il_gateway_senza_registro(monkeypatch):
    import urllib.request as U
    visto = {}

    class _R:
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def read(self): return json.dumps(_risposta("ok")).encode()

    def finto_urlopen(req, timeout=None):
        visto["url"], visto["body"], visto["timeout"] = req.full_url, json.loads(req.data), timeout
        return _R()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "k")
    monkeypatch.setattr(U, "urlopen", finto_urlopen)
    monkeypatch.setattr(GW, "_log_db", lambda *a, **k: pytest.fail("nessun registro costi"))
    monkeypatch.setattr(GW, "_log", lambda *a, **k: pytest.fail("nessun registro costi"))
    tools = [{"name": "a"}, {"name": "b"}]
    C._chiama_modello("m", [{"role": "user", "content": "x"}], 8192, system="S", tools=tools)
    b = visto["body"]
    assert visto["url"] == GW._ANTHROPIC_URL
    assert b["system"] == [{"type": "text", "text": "S", "cache_control": {"type": "ephemeral"}}]
    assert b["tools"][-1]["cache_control"] == {"type": "ephemeral"} and "cache_control" not in tools[-1]
    assert "temperature" not in b and "stream" not in b and b["max_tokens"] == 8192


@pytest.mark.parametrize("grezzo", ["Maillard, carne.", " diluizione ,  ghiaccio\n", "", "a, b, c, d, e, f", "\x07Osmosi\n\n\n, sale"])
def test_estrazione_termini_identica_a_quella_della_chat(monkeypatch, grezzo):
    visti = []

    def finto_gateway(prompt, max_tokens=600):
        visti.append((prompt, max_tokens))
        return GW._sanitize(grezzo) if grezzo else None
    monkeypatch.setattr(ai, "_haiku_raw", finto_gateway)
    q = PER_ID["D1"]["q"]
    attesi = ai.estrai_entita(q)
    assert visti == [(C.prompt_estrazione(q), 40)]                       # stesso prompt, stessi 40 token
    registro = {}
    fatti = C.estrai_entita_diretta(q, lambda m, msg, mt, **k: (msg[0]["content"] == C.prompt_estrazione(q) and mt == 40
                                                                 and m == GW._MODEL_HAIKU) and _risposta(grezzo) or pytest.fail("chiamata diversa"), registro)
    assert fatti == attesi


def test_controllo_numeri():
    r = C.controllo_numeri("Tra 54-56 °C, riposo 0,5 ore, poi 1.000 g e 72 °C.", "Manzo a 54 gradi?",
                           "manzo 54-56°C ... 0.5 h ... 1000 g")
    voci = {v["numero"]: v["trovato_in"] for v in r["numeri"]}
    assert voci["54"] == ["domanda", "prompt"] and voci["56"] == ["prompt"]
    assert voci["0,5"] == ["prompt"] and voci["1.000"] == ["prompt"]
    assert r["non_trovati"] == ["72"]


# ───────────────────────── nessun log su database per le richieste lente ─────────────────────────

def test_richieste_lente_dello_strumento_non_si_registrano(monkeypatch):
    import app as A
    scritte = []
    monkeypatch.setattr(A.oss, "log_write", lambda *a, **k: scritte.append(a))
    orologio = {"t": 1000.0}

    def avanza():
        orologio["t"] += 5.0
        return orologio["t"]
    monkeypatch.setattr(A._time, "time", avanza)
    c = A.app.test_client()
    c.get("/admin/collaudo-esteso")
    assert not any(a[0] == "WARN" for a in scritte)
    c.get("/health")                  # controprova: le altre richieste lente si registrano ancora
    assert any(a[0] == "WARN" for a in scritte)
