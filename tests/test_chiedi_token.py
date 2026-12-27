"""Chiedi riconosce l'account (PR chiedi-token).

Prima la pagina Chiedi mandava solo X-Device-Id: (a) il food cost della chat non vedeva il
listino dell'account (il Quaderno è sull'account dalla #835); (b) chi è Pro riceveva il modello
del gratuito; (c) le 3 domande gratuite al giorno erano contate per dispositivo anche da collegati.

Qui: Postgres VERO usa-e-getta (tests/quaderno_account_ambiente.py: initdb, spento alla fine),
API vere di accesso/listino/chat. AI SIMULATA: nessuna chiamata a un modello, si registra solo
QUALE modello il server avrebbe chiesto. Grafo finto (nessun nodo serve qui).

Regola contro l'abuso (scelta di questa PR, vedi «Decisione per Michele» nel testo per il
revisore): per un collegato GRATUITO le 3 domande sono una quota UNICA dell'account e del
dispositivo da cui chiede (righe di oggi dell'account da qualunque telefono + righe di oggi di
questo dispositivo, anche anonime). Alternare anonimo/collegato, o più account gratuiti, sullo
stesso telefono non azzera il conto. Pro: nessun conto."""
import json
import uuid

import pytest

import ai_gateway as GW
import routes.chat as chat
import utils

from quaderno_account_ambiente import pg_q, nuovo_db, collega  # noqa: F401

DEV_1 = "11111111-1111-4111-8111-111111111111"
DEV_2 = "22222222-2222-4222-8222-222222222222"
DEV_3 = "33333333-3333-4333-8333-333333333333"


class _Ris:
    def fetchone(self):
        return None

    def fetchall(self):
        return []


class _GrafoVuoto:
    def execute(self, *a, **k):
        return _Ris()


def _contesto_finto(*a, **k):
    return {"fenomeni": [{"id": "fen-x", "name": "Fenomeno finto", "data": {}, "collegamenti": []}]}


def prepara(mp, nuova, dsn, base):
    """App di prova: API vere (accesso, listino, Quaderno, chat) sul Postgres usa-e-getta,
    grafo finto, AI SIMULATA. Restituisce (app, reg, tok): reg["modelli"] = modelli chiesti,
    reg["tool"] = True perché il «modello» chieda il food cost; tok = token di prova."""
    app, _posta = collega(mp, nuova, dsn, base)

    def chiudi(c):
        try:
            c.close()
        except Exception:
            pass
    mp.setattr(chat, "_get_conn", nuova)
    mp.setattr(chat, "_release_conn", chiudi)
    mp.setattr(chat, "DATABASE_URL", "postgres://test-locale")
    mp.delenv("MATTER_ORCHESTRATORE_PAGINA", raising=False)
    mp.delenv("MATTER_ORCHESTRATORE_PAGINA_DEVICE", raising=False)
    # grafo e contorno del prompt: finti (non è quello che si prova qui)
    mp.setattr(chat, "carica_grafo", lambda: _GrafoVuoto())
    mp.setattr(chat, "cerca_contesto", _contesto_finto)
    mp.setattr(chat, "cerca_fuzzy", _contesto_finto)
    mp.setattr(chat, "estrai_entita", lambda *a, **k: [])
    mp.setattr(chat, "costruisci_prompt", lambda *a, **k: "REGOLE\n\nCONTESTO DAL GRAFO:\nctx")
    mp.setattr(chat, "log_evento", lambda *a, **k: 1)
    for nome in ("_contesto_ricette_abbinamenti", "_contesto_memoria_utente",
                 "_contesto_knowledge_module", "_contesto_manifest"):
        mp.setattr(chat, nome, lambda *a, **k: "")
    mp.setattr(chat, "_guida_risposta", lambda *a, **k: ("", ""))
    mp.setattr(utils, "limite_ai_rotta", lambda *a, **k: None)

    # AI SIMULATA. Streaming: se reg["tool"], alla prima chiamata il «modello» chiede lo strumento
    # costo_voce (200 g di burro, prezzo di vendita 10 €), alla seconda scrive una riga.
    reg = {"modelli": [], "tool": False}

    def stream_finto(model, messages, **k):
        reg["modelli"].append(model)
        ultimo = messages[-1]["content"]
        if isinstance(ultimo, list):       # risposta al tool → testo finale
            yield {"tipo": "testo", "delta": "Ecco il food cost."}
            yield {"tipo": "stop"}
            return
        if reg.get("tool"):
            yield {"tipo": "tool_use", "id": "tu-1", "name": "costo_voce",
                   "input": {"nome": "Prova", "prezzo_vendita": 10,
                             "ingredienti": [{"nome": "burro", "grammi": 200}]}}
        else:
            yield {"tipo": "testo", "delta": "Risposta simulata."}
        yield {"tipo": "stop"}

    def call_finto(model, messages, **k):
        reg["modelli"].append(model)
        return {"content": [{"type": "text", "text": "Risposta simulata."}]}, {}

    mp.setattr(GW, "_anthropic_stream", stream_finto)
    mp.setattr(GW, "_anthropic_call", call_finto)
    mp.setattr(GW, "_gpt_chat", lambda *a, **k: None)   # nessun ripiego GPT: si va sul modello del piano
    app.register_blueprint(chat.bp)

    # utenti e sessioni scritti direttamente nel database di prova (email .invalid, inventate)
    c = nuova()
    cur = c.cursor()
    tok = {}
    for chi, piano in (("free", "free"), ("free2", "free"), ("pro", "pro")):
        cur.execute("INSERT INTO utenti (email, password_h, piano, attivo) VALUES (%s,'x',%s,TRUE) RETURNING id",
                    (f"prova-{chi}@esempio.invalid", piano))
        uid = cur.fetchone()[0]
        tok[chi] = "tok-" + chi + "-" + uuid.uuid4().hex
        cur.execute("INSERT INTO sessioni (token, user_id) VALUES (%s,%s)", (tok[chi], uid))
        tok[chi + "_id"] = uid
    tok["scaduto"] = "tok-scaduto-" + uuid.uuid4().hex
    cur.execute("INSERT INTO sessioni (token, user_id, scade) VALUES (%s,%s, NOW() - INTERVAL '1 day')",
                (tok["scaduto"], tok["free_id"]))
    c.commit()
    c.close()
    return app, reg, tok


def azzera(nuova, reg):
    """Tabella delle domande gratuite e listini vuoti, limitatori azzerati."""
    c = nuova()
    cur = c.cursor()
    cur.execute("CREATE TABLE IF NOT EXISTS trial_chat (id SERIAL PRIMARY KEY, ip TEXT, user_id INTEGER, "
                "ts TIMESTAMPTZ DEFAULT NOW(), device_id TEXT)")
    cur.execute("DELETE FROM trial_chat")
    cur.execute("SELECT to_regclass('quaderno_record')")
    if cur.fetchone()[0]:
        cur.execute("DELETE FROM quaderno_record")      # listini dei test precedenti
    c.commit()
    c.close()
    for nome in ("_rate_store_ai", "_rate_store"):
        if hasattr(utils, nome):
            getattr(utils, nome).clear()
    reg["modelli"].clear()
    reg["tool"] = False


@pytest.fixture(scope="module")
def amb(pg_q):  # noqa: F811
    nuova, dsn = nuovo_db(pg_q)
    with pytest.MonkeyPatch.context() as mp:
        app, reg, tok = prepara(mp, nuova, dsn, "http://127.0.0.1")
        yield {"c": app.test_client(), "reg": reg, "tok": tok, "nuova": nuova}


@pytest.fixture
def a(amb):
    """Ogni test parte con la tabella delle domande gratuite vuota e il limitatore azzerato."""
    azzera(amb["nuova"], amb["reg"])
    return amb


def _h(dev, tok=None):
    h = {"X-Device-Id": dev, "Content-Type": "application/json"}
    if tok:
        h["X-Token"] = tok
    return h


def _stream(a, dev, tok=None, domanda="Perché la carne non rosola?"):
    r = a["c"].post("/chiedi/stream?lang=it", headers=_h(dev, tok), data=json.dumps({"domanda": domanda}))
    corpo = r.get_data(as_text=True)
    eventi = []
    for riga in corpo.split("\n"):
        if riga.startswith("data:"):
            eventi.append(json.loads(riga[5:].strip()))
    return r.status_code, eventi, corpo


def _bloccante(a, dev, tok=None):
    r = a["c"].post("/chiedi", headers=_h(dev, tok),
                    data=json.dumps({"domanda": "Perché la carne non rosola?", "lang": "it"}))
    return r.status_code, r.get_json()


# ── (b) modello del piano ─────────────────────────────────────────────────────

def test_pro_con_token_riceve_sonnet_in_streaming_e_nel_ripiego(a):
    st, ev, _ = _stream(a, DEV_1, a["tok"]["pro"])
    assert st == 200 and any(e.get("tipo") == "token" for e in ev)
    st2, d = _bloccante(a, DEV_1, a["tok"]["pro"])
    assert st2 == 200 and d.get("risposta")
    assert a["reg"]["modelli"] and set(a["reg"]["modelli"]) == {GW._MODEL_SONNET}


def test_pro_senza_token_e_trattato_da_anonimo_quindi_haiku(a):
    _stream(a, DEV_1)
    _bloccante(a, DEV_1)
    assert set(a["reg"]["modelli"]) == {GW._MODEL_HAIKU}


def test_gratuito_con_token_haiku_mai_sonnet_anche_nel_ripiego(a):
    _stream(a, DEV_1, a["tok"]["free"])
    _bloccante(a, DEV_1, a["tok"]["free"])
    assert GW._MODEL_SONNET not in a["reg"]["modelli"]
    assert set(a["reg"]["modelli"]) == {GW._MODEL_HAIKU}


def test_anonimo_nel_ripiego_bloccante_non_riceve_piu_sonnet(a):
    # prima della PR il ripiego /chiedi usava Sonnet per chiunque
    st, d = _bloccante(a, DEV_2)
    assert st == 200 and a["reg"]["modelli"] == [GW._MODEL_HAIKU]


def test_token_scaduto_nessun_errore_e_trattato_per_dispositivo(a):
    st, ev, corpo = _stream(a, DEV_1, a["tok"]["scaduto"])
    assert st == 200 and any(e.get("tipo") == "token" for e in ev)
    assert "errore" not in corpo.lower()
    st2, d = _bloccante(a, DEV_1, a["tok"]["scaduto"])
    assert st2 == 200 and d.get("risposta")
    assert set(a["reg"]["modelli"]) == {GW._MODEL_HAIKU}
    # contato per dispositivo, nessuna riga col suo id
    c = a["nuova"](); cur = c.cursor()
    cur.execute("SELECT user_id, device_id FROM trial_chat ORDER BY id")
    righe = cur.fetchall(); c.close()
    assert righe == [(None, DEV_1), (None, DEV_1)]


# ── (c) quota gratuita per account ────────────────────────────────────────────

def test_collegato_gratuito_conta_per_account_su_ogni_telefono(a):
    t = a["tok"]["free"]
    assert _stream(a, DEV_1, t)[0] == 200
    assert _stream(a, DEV_2, t)[0] == 200
    assert _bloccante(a, DEV_3, t)[0] == 200
    st, d = _bloccante(a, "44444444-4444-4444-8444-444444444444", t)   # quarto telefono, stesso account
    assert st == 402 and d["trial_esaurito"] is True and d["motivo"] == "utente"
    c = a["nuova"](); cur = c.cursor()
    cur.execute("SELECT DISTINCT user_id FROM trial_chat")
    assert cur.fetchall() == [(a["tok"]["free_id"],)]
    c.close()


def test_anonimo_resta_per_dispositivo(a):
    for _ in range(3):
        assert _stream(a, DEV_1)[0] == 200
    st, d = _bloccante(a, DEV_1)
    assert st == 402 and d["motivo"] == "device"
    assert _stream(a, DEV_2)[0] == 200      # altro telefono anonimo: le sue 3


def test_pro_non_consuma_la_quota(a):
    for _ in range(5):
        assert _stream(a, DEV_1, a["tok"]["pro"])[0] == 200
    c = a["nuova"](); cur = c.cursor()
    cur.execute("SELECT COUNT(*) FROM trial_chat")
    assert cur.fetchone()[0] == 0
    c.close()


# ── abuso: alternare collegato / anonimo sullo stesso telefono ────────────────

def test_anonimo_poi_accesso_gratuito_non_riparte_da_zero(a):
    for _ in range(3):
        assert _stream(a, DEV_1)[0] == 200
    st, d = _bloccante(a, DEV_1, a["tok"]["free"])
    assert st == 402 and d["motivo"] == "utente"
    assert _stream(a, DEV_1, a["tok"]["free"])[0] == 402


def test_collegato_poi_esci_non_riparte_da_zero(a):
    for _ in range(3):
        assert _stream(a, DEV_1, a["tok"]["free"])[0] == 200
    st, d = _bloccante(a, DEV_1)                     # «Esci»: stesso telefono, senza token
    assert st == 402 and d["motivo"] == "device"


def test_alternare_a_meta_non_da_piu_di_tre(a):
    t = a["tok"]["free"]
    seq = [None, t, None, t, None, t]
    concesse = sum(1 for tok in seq if _stream(a, DEV_1, tok)[0] == 200)
    assert concesse == 3


def test_secondo_account_gratuito_sullo_stesso_telefono_non_aggiunge_domande(a):
    for _ in range(3):
        assert _stream(a, DEV_1, a["tok"]["free"])[0] == 200
    assert _stream(a, DEV_1, a["tok"]["free2"])[0] == 402
    # ma il secondo account, da un ALTRO telefono, ha le sue 3
    assert _stream(a, DEV_2, a["tok"]["free2"])[0] == 200


def test_il_pro_sullo_stesso_telefono_non_e_bloccato_dalle_anonime(a):
    for _ in range(3):
        _stream(a, DEV_1)
    st, ev, _ = _stream(a, DEV_1, a["tok"]["pro"])
    assert st == 200 and a["reg"]["modelli"][-1] == GW._MODEL_SONNET


# ── (a) food cost della chat col listino dell'account ─────────────────────────

def _costo_voce(ev):
    w = [e for e in ev if e.get("tipo") == "widget" and e.get("widget") == "costo_voce"]
    assert w, "widget costo_voce non arrivato"
    return w[0]["dati"]


def test_food_cost_della_chat_usa_il_listino_dell_account(a):
    t = a["tok"]["free"]
    # prezzo salvato da un ALTRO telefono, sull'account
    r = a["c"].post("/v1/listino", headers=_h(DEV_2, t),
                    data=json.dumps({"ingrediente": "burro", "prezzo_kg": 20}))
    assert r.status_code == 200, r.get_data(as_text=True)
    a["reg"]["tool"] = True
    st, ev, _ = _stream(a, DEV_1, t, domanda="Quanto costa 200 g di burro a porzione?")
    assert st == 200
    d = _costo_voce(ev)
    assert d["ingredienti"][0]["fonte"] == "tuo" and d["ingredienti"][0]["prezzo_kg"] == 20
    assert d["n_tuo"] == 1 and d["fonte"] == "dal tuo listino"
    assert d["costo_totale"] == pytest.approx(4.0)


def test_food_cost_senza_token_non_vede_il_listino_dell_account(a):
    t = a["tok"]["free"]
    a["c"].post("/v1/listino", headers=_h(DEV_2, t), data=json.dumps({"ingrediente": "burro", "prezzo_kg": 20}))
    a["reg"]["tool"] = True
    st, ev, _ = _stream(a, DEV_3, None, domanda="Quanto costa 200 g di burro a porzione?")
    assert st == 200
    d = _costo_voce(ev)
    assert d["ingredienti"][0]["fonte"] != "tuo" and d["n_tuo"] == 0


def test_food_cost_con_token_scaduto_ripiega_sul_dispositivo_senza_errori(a):
    a["c"].post("/v1/listino", headers=_h(DEV_3), data=json.dumps({"ingrediente": "burro", "prezzo_kg": 9}))
    a["reg"]["tool"] = True
    st, ev, corpo = _stream(a, DEV_3, a["tok"]["scaduto"], domanda="Quanto costa 200 g di burro a porzione?")
    assert st == 200
    d = _costo_voce(ev)
    assert d["ingredienti"][0]["prezzo_kg"] == 9 and d["ingredienti"][0]["fonte"] == "tuo"


# ── le pagine mandano il token (controllo sul testo delle pagine) ─────────────

def test_le_pagine_che_chiedono_mandano_l_identita_con_idH():
    import os
    import re
    from js_funzioni import RADICE
    for nome, attese in (("chat-nuovo.html", ("/chiedi/stream", "/chiedi")), ("analizza.html", ("/chiedi",))):
        with open(os.path.join(RADICE, "templates", nome), encoding="utf-8") as f:
            src = f.read()
        assert "function idH(" in src and "X-Token" in src, nome
        for percorso in attese:
            # ogni fetch verso /chiedi o /chiedi/stream ha headers: idH(...)
            for m in re.finditer(r'fetch\("' + re.escape(percorso) + r'(\?[^"]*)?"[^)]*?\{', src):
                blocco = src[m.end():m.end() + 300]
                if percorso == "/chiedi" and m.group(0).startswith('fetch("/chiedi/stream'):
                    continue
                assert re.search(r"headers\s*:\s*idH\(", blocco), (nome, percorso, blocco[:120])


# ── riserva del revisore 25/12: la quota condivisa va detta dove si vede il limite ──
# «La quota condivisa sul telefono con due account gratuiti va comunicata chiaramente.»

QUOTA_PEZZI = {"it": ("3 domande", "account", "telefono", "un altro account gratuito"),
               "en": ("3 questions", "account", "phone", "another free account"),
               "es": ("3 preguntas", "cuenta", "teléfono", "otra cuenta gratuita")}


def _chat_src():
    import os
    from js_funzioni import RADICE
    with open(os.path.join(RADICE, "templates", "chat-nuovo.html"), encoding="utf-8") as f:
        return f.read()


def test_riga_del_piano_gratuito_dice_la_quota_condivisa_nelle_tre_lingue():
    import re
    src = _chat_src()
    riga = re.search(r"^\s*ctx_piano: \{(.*)\},$", src, re.M).group(1)
    testi = dict(re.findall(r'(it|en|es):"([^"]+)"', riga))
    assert set(testi) == {"it", "en", "es"}
    for lingua, pezzi in QUOTA_PEZZI.items():
        for pz in pezzi:
            assert pz in testi[lingua], (lingua, pz)
    # il testo IT è anche quello scritto nell'HTML, visibile prima del cambio lingua
    assert 'data-i18n="ctx_piano">' + testi["it"] + "</p>" in src


def test_riquadro_del_limite_dice_la_quota_condivisa_nelle_tre_lingue():
    import re
    src = _chat_src()
    blocco = src[src.index("var QUOTA_CONDIVISA = {"):src.index("function mostraPaywall(pw, motivo)")]
    testi = dict(re.findall(r'(it|en|es):"([^"]+)"', blocco))
    assert set(testi) == {"it", "en", "es"}
    for lingua, pezzi in QUOTA_PEZZI.items():
        for pz in pezzi:
            assert pz in testi[lingua], (lingua, pz)
    # il 402 passa il motivo del server; la riga compare per account/dispositivo, non per la rete
    assert "window.mostraPaywall(d.paywall || {}, d.motivo)" in src
    assert '(motivo && motivo !== "rete") ? \'<p class="ms-sub pw-quota">\'' in src

