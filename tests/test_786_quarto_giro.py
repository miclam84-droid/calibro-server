"""PR #786 — quarto giro di correzioni (verifica interna giro 4 del 28/12/2026, su e572c9e).

1. P1 REGRESSIONE (classe «la separazione dei valori svuota un campo strutturale»): in _testo_contesto_scheda
   il nome di una scheda («Salmone sous vide 50°C», «Huevos pasteurizados 65 °C», «Olio aromatizzato 4°C»)
   veniva separato, diventava "" e la condizione sul nome faceva cadere TUTTA la scheda, punto critico e
   blocco BLOCCANTE compresi (su master «abbattere a -20°C per 24 h» arrivava al modello). Ora:
   - gli IDENTIFICATORI (nome, titolo, id, categoria, nome del fenomeno, nome degli ingredienti e dei piatti)
     non si separano MAI (ai.CHIAVI_IDENTIFICATIVE); se contengono un valore di sicurezza ne va una copia nel
     blocco (ai.righe_identificatore);
   - nessuna condizione su un campo fa cadere gli altri: una scheda esce se ha QUALUNQUE contenuto, e le righe
     di sicurezza di TUTTE le schede presenti restano nel blocco.
   Test di PROPRIETÀ per ogni via (schede ricetta/ingrediente/fenomeno/Planner via /chiedi vera, ricetta del
   DB, Quaderno): ogni valore di sicurezza dato in input compare nel prompt finale (oracolo: il testo del
   valore), con nomi che contengono parole di sicurezza e cifre in IT/EN/ES. CONFRONTO con master (copia
   congelata del codice di master per le schede): tutto ciò che su master arrivava al modello arriva anche qui.
2. Decisione del titolare (28/12): la regola 5 non fa più tacere i valori. Un valore di sicurezza senza fonte
   puntuale si riporta comunque, con la nota «fonte da verificare — come limite di sicurezza vale il piano
   HACCP del locale»; vietato presentarlo come sicuro/garantito o come limite critico. Regola B armonizzata con
   la regola 9: un valore senza stato è «non verificato», non «orientativo». Test di SIGNIFICATO in tre lingue.
3. Mutazioni sopravvissute del giro 4: K3b (regola 5 ES rovesciata con frammenti intatti) e K1 (nota HACCP EN
   «no need to check») cadono per SIGNIFICATO (_indebolimenti); K5 (chiave «temperatura interna») e K8 (stato
   IT nelle righe EN/ES senza fonte) hanno il loro test. «vacuum cooking» → «vacuum-packed / sous vide».
4. Lessico EN/ES per spostare valori NEL blocco (solo verso il più prudente) e finestra di una frase.

Regole lessicali (TEST-5): regressione, non prova di assenza. Nessuna AI, nessuna rete, nessuna domanda di
collaudo: modello finto, testi segnaposto.
"""
import json
import random
import re

import pytest

import ai
import routes.chat as RC

LINGUE = ("it", "en", "es")
TITOLO = ai.TITOLO_SICUREZZA.strip("\n")

# ═════════════════════════ 1. gli identificatori non si separano mai ═════════════════════════

# Nomi con parola di sicurezza + cifra, in tre lingue (i tre del verificatore per primi).
NOMI = {
    "it": ["Salmone sous vide 50°C", "Olio aromatizzato 4°C", "Tartare abbattuta -20°C 24 h", "Pollo al cuore 74°C",
           "Uova pastorizzate 65°C", "Conserva pH < 4,6"],
    "en": ["Sous vide salmon 50°C", "Chicken core temp 74°C", "Pasteurized eggs 65°C",
           "Blast chilled tartare -20°C 24 h", "Safe mayo 4°C"],
    "es": ["Huevos pasteurizados 65 °C", "Salmón al vacío 50 °C", "Pollo núcleo 74 °C",
           "Boquerones congelar -20 °C 24 h", "Mayonesa segura 4 °C"],
}
# Valori di sicurezza nei campi-valore (oracolo: il testo del valore deve comparire nel prompt finale).
VALORI = {
    "it": ["abbattere a -20°C per 24 h prima della cottura", "aglio in olio: rischio botulino, max 4 giorni a 4°C",
           "pastorizzare a 65°C per 10 min"],
    "en": ["freeze at -20°C for 24 h against anisakis", "hold soup above 140°F", "core temp 74°C for 2 min"],
    "es": ["mantener 65 °C 10 min para pasteurizar", "enfriar de 60 a 10 °C en 2 horas",
           "congelar a -20 °C 24 h por anisakis"],
}


def _casi():
    for lang in LINGUE:
        for i, nome in enumerate(NOMI[lang]):
            yield lang, nome, VALORI[lang][i % len(VALORI[lang])]


def _schede(nome, valore):
    """Ogni via delle schede aperte dal client, col nome di sicurezza e un valore di sicurezza."""
    return {
        "ricetta": {"ricetta": {"nome": nome, "ingredienti": [{"nome": "salmone"}, nome], "punto_critico": valore,
                                "numeri": {"cottura": "50°C 20 min"}}},
        "ricetta_numeri": {"ricetta": {"nome": nome, "numeri": {"fase": valore}}},
        "ingrediente": {"ingrediente": {"nome": nome, "caratteristica": valore}},
        "fenomeno": {"fenomeno": nome, "target": valore},
        "planner": {"planner": {"ricette": [nome, {"nome": nome, "nota": valore}]}},
    }


def _cornice_e_blocco(t):
    return tuple(t.split(TITOLO, 1)) if TITOLO in t else (t, "")


def _nel(testo, valore):
    """Il valore compare nel testo (così com'è, o senza le fonti scritte dentro: ai.togli_fonti)."""
    return valore in testo or ai.togli_fonti(valore) in testo


@pytest.fixture
def chiedi(monkeypatch):
    """La rotta /chiedi VERA con il modello finto: ritorna il prompt finale mandato al modello."""
    monkeypatch.delenv("ADMIN_SECRET", raising=False)
    monkeypatch.setattr(ai, "_haiku_raw", lambda prompt, max_tokens=600: "")
    import app as A
    import utils
    client = A.app.test_client()
    visti, n = [], [0]
    monkeypatch.setattr(RC, "chiedi_mistral", lambda prompt, history=None, **k: (visti.append(prompt), "ok")[1])

    def _chiedi(scheda, lang="it"):
        for nome in ("_rate_store", "_rate_store_ai"):
            if hasattr(utils, nome):
                monkeypatch.setattr(utils, nome, {})
        n[0] += 1
        r = client.post("/chiedi", json={"domanda": "Dimmi qualcosa su questo", "lang": lang, "contesto": scheda},
                        environ_base={"REMOTE_ADDR": f"10.7.{n[0] // 250}.{n[0] % 250}"})
        assert r.status_code == 200, r.data[:200]
        return visti[-1]
    return _chiedi


def test_i_tre_casi_del_verificatore_via_chiedi(chiedi):
    """nome_scheda.py del verificatore (giro 4): su e572c9e il valore spariva in tutti e tre i casi."""
    casi = [
        ("it", {"ricetta": {"nome": "Salmone sous vide 50°C", "ingredienti": [{"nome": "salmone"}],
                            "punto_critico": "abbattere a -20°C per 24 h prima della cottura",
                            "numeri": {"cottura": "50°C 20 min"}}}, "abbattere a -20°C per 24 h prima della cottura"),
        ("es", {"ricetta": {"nome": "Huevos pasteurizados 65 °C", "punto_critico": "mantener 65 °C 10 min"}},
         "mantener 65 °C 10 min"),
        ("it", {"ingrediente": {"nome": "Olio aromatizzato 4°C",
                                "caratteristica": "aglio in olio: rischio botulino, max 4 giorni a 4°C"}},
         "aglio in olio: rischio botulino, max 4 giorni a 4°C"),
    ]
    for lang, sc, valore in casi:
        p = chiedi(sc, lang)
        domanda = p.split("DOMANDA:", 1)[1]
        nome = (sc.get("ricetta") or sc.get("ingrediente"))["nome"]
        assert f"'{nome}'" in domanda, domanda[:200]                  # il nome resta intero
        assert valore in domanda                                      # il valore arriva al modello
        if ai.frase_di_sicurezza(valore):
            assert TITOLO in domanda and valore in domanda.split(TITOLO, 1)[1]


def test_proprieta_ogni_valore_di_sicurezza_arriva_al_modello_da_ogni_scheda(chiedi):
    """Per ogni via delle schede (rotta /chiedi vera), nomi di sicurezza in tre lingue: il valore di sicurezza
    dato in input compare nel prompt finale, nel blocco; il nome compare intero; mai «''»."""
    male = []
    for lang, nome, valore in _casi():
        for via, sc in _schede(nome, valore).items():
            p = chiedi(sc, lang)
            domanda = p.split("DOMANDA:", 1)[1]
            cornice, blocco = _cornice_e_blocco(domanda)
            if not _nel(blocco, valore):
                male.append((lang, via, nome, "valore assente dal blocco"))
            if nome not in cornice:
                male.append((lang, via, nome, "nome non intero"))
            if "''" in cornice:
                male.append((lang, via, nome, "nome vuoto"))
    assert male == []


def _valori_db_e_quaderno(lang, nome, valore):
    class _Rows:
        def __init__(self, rows): self.rows = rows
        def fetchall(self): return self.rows

    class _Db:
        def execute(self, sql, params=()):
            return _Rows([{"nome": nome, "punto_critico": valore, "numeri": json.dumps({"cottura": valore})}]
                         if "FROM ricette" in sql else [])
    db = RC._contesto_ricette_abbinamenti(_Db(), "come faccio questa ricetta oggi", lang)
    quad = RC._blocco_memoria([(nome, 74, "°C", ""), ("misura", valore, "", "")], [(nome, valore)])
    return db, quad


def test_proprieta_ricetta_del_database_e_quaderno():
    male = []
    for lang, nome, valore in _casi():
        db, quad = _valori_db_e_quaderno(lang, nome, valore)
        for via, t in (("db", db), ("quaderno", quad)):
            cornice, blocco = _cornice_e_blocco(t)
            if not _nel(blocco, valore):
                male.append((lang, via, nome, "valore"))
            if nome not in t:
                male.append((lang, via, nome, "nome"))
        assert f"### Ricetta di riferimento: {nome} (" in db, nome           # il nome resta nell'intestazione
        if ai.frase_di_sicurezza(nome):                                       # e la sua copia nel blocco
            assert f"ricetta di riferimento (nome): {nome} · " in db.split(TITOLO, 1)[1], nome
    assert sum(ai.frase_di_sicurezza(n) for lang in LINGUE for n in NOMI[lang]) >= 12
    assert male == []


def test_quaderno_arriva_al_prompt_della_rotta(monkeypatch):
    """Il Quaderno passa dalla rotta /chiedi vera: misura con nome di sicurezza, valore di sicurezza nel
    prompt finale (DB finto in sola memoria, modello finto)."""
    # la lettura dal database è sostituita dalle sue righe; il testo lo fa il codice vero (_blocco_memoria)
    righe = [("Salmone sous vide 50°C", "abbattere a -20°C per 24 h", "", "")]
    monkeypatch.delenv("ADMIN_SECRET", raising=False)
    monkeypatch.setattr(ai, "_haiku_raw", lambda prompt, max_tokens=600: "")
    monkeypatch.setattr(RC, "_contesto_memoria_utente", lambda device_id: RC._blocco_memoria(righe, [])
                        if device_id else "")
    import app as A
    import utils
    for nome in ("_rate_store", "_rate_store_ai"):
        if hasattr(utils, nome):
            monkeypatch.setattr(utils, nome, {})
    visti = []
    monkeypatch.setattr(RC, "chiedi_mistral", lambda prompt, history=None, **k: (visti.append(prompt), "ok")[1])
    r = A.app.test_client().post("/chiedi", json={"domanda": "Dimmi qualcosa su questo", "lang": "it"},
                                 headers={"X-Device-Id": "00000000-0000-4000-8000-000000000000"},
                                 environ_base={"REMOTE_ADDR": "10.8.0.1"})
    assert r.status_code == 200 and visti
    assert TITOLO in visti[-1] and "abbattere a -20°C per 24 h" in visti[-1].split(TITOLO, 1)[1]
    assert "Salmone sous vide 50°C" in visti[-1]


def test_nessuna_condizione_su_un_campo_fa_cadere_gli_altri():
    t = RC._testo_contesto_scheda
    # nome vuoto o mancante: punto critico e blocco restano
    for sc in ({"ricetta": {"nome": "", "punto_critico": "abbattere a -20°C per 24 h"}},
               {"ricetta": {"punto_critico": "abbattere a -20°C per 24 h"}},
               {"ingrediente": {"caratteristica": "aglio in olio: rischio botulino, max 4 giorni a 4°C"}},
               {"fenomeno": "", "target": "pH 4.6 soglia di sicurezza"}):
        testo = t(sc)
        assert TITOLO in testo, sc
        assert "senza nome" in testo and "''" not in testo, testo[:120]
    # due schede insieme: la cornice è quella dell'ultima, ma il blocco tiene le righe di tutte e due
    testo = t({"fenomeno": "Acidità", "target": "pH 4.6 soglia di sicurezza",
               "ricetta": {"nome": "Pane", "punto_critico": "cuocere fino a 96°C al cuore"}})
    cornice, blocco = _cornice_e_blocco(testo)
    assert "la ricetta 'Pane'" in cornice and "pH 4.6 soglia di sicurezza" in blocco
    assert "cuocere fino a 96°C al cuore" in blocco
    # scheda con soli valori di sicurezza: cornice e blocco
    for sc in ({"ricetta": {"numeri": {"abbattimento": "-20 °C"}}}, {"ingrediente": {"uso_tipico": "sous vide 56°C"}}):
        testo = t(sc)
        assert testo.startswith("[L'utente") and TITOLO in testo, testo[:80]
    # scheda vuota: niente
    assert t({"ricetta": {"nome": ""}}) == "" and t({}) == "" and t({"planner": {"ricette": []}}) == ""


def test_fenomeno_col_nome_di_sicurezza_non_esce_vuoto():
    for nome in ("Pastorizzazione 72°C", "Abbattimento -18°C", "Zona di pericolo 4-60°C", "Pasteurización 72 °C"):
        testo = RC._testo_contesto_scheda({"fenomeno": nome, "target": "72°C 15 s"})
        assert f"scheda del fenomeno '{nome}'" in testo and "''" not in testo, testo[:120]
        assert f"fenomeno della scheda (nome): {nome}" in testo.split(TITOLO, 1)[1]     # copia nel blocco


def test_identificatori_nei_dizionari_restano_interi_e_danno_il_nome_al_valore():
    testo = RC._testo_contesto_scheda({"planner": {"ricette": [{"nome": "Salmone sous vide 50°C",
                                                                "nota": "abbattere -20°C 24 h"}]}})
    cornice, blocco = _cornice_e_blocco(testo)
    assert "nome: Salmone sous vide 50°C" in cornice and "abbattere" not in cornice
    assert "menu del Planner («Salmone sous vide 50°C».nota): abbattere -20°C 24 h" in blocco
    assert "menu del Planner (nome): Salmone sous vide 50°C" in blocco
    # nei numeri di una ricetta: «nome», «titolo», «id», «categoria» restano nel testo
    testo = RC._testo_contesto_scheda({"ricetta": {"nome": "R", "numeri": {
        "fasi": [{"titolo": "Abbattimento 3°C", "id": "f-74", "categoria": "sicurezza 1", "t": "4 °C"}]}}})
    cornice, _b = _cornice_e_blocco(testo)
    for v in ("titolo: Abbattimento 3°C", "id: f-74", "categoria: sicurezza 1"):
        assert v in cornice, v
    assert ai._chiave_identificativa("fasi.titolo") and ai._chiave_identificativa("Nombre")
    assert not ai._chiave_identificativa("nota") and not ai._chiave_identificativa("nome.t")


def test_nomi_nel_grafo_e_nei_prodotti_restano_e_hanno_la_copia():
    ctx = {"fenomeni": [{"name": "Pastorizzazione 72°C", "domain": "cucina", "data": {"scheda": "Testo."},
                         "collegamenti": []}],
           "prodotti_fisici": [{"nome": "Salmone abbattuto -20°C 24 h", "brix": 1}]}
    u = ai.costruisci_prompt("d", ctx, lang="it").split("\n\nCONTESTO DAL GRAFO:\n", 1)[1]
    resto, blocco = _cornice_e_blocco(u)
    assert "### Fenomeno: Pastorizzazione 72°C (cucina)" in resto and "Salmone abbattuto -20°C 24 h:" in resto
    assert "fenomeno (nome): Pastorizzazione 72°C" in blocco and "prodotto (nome): Salmone abbattuto -20°C 24 h" in blocco


# ── confronto con master: nessuna informazione persa ──
def _scheda_master(contesto_scheda):
    """Copia CONGELATA del codice di master (0c3626d, routes/chat.py, /chiedi) che costruiva il testo della
    scheda davanti alla domanda. Non usa nulla della PR."""
    domanda_arricchita = ""
    if contesto_scheda and isinstance(contesto_scheda, dict):
        fen = (contesto_scheda.get("fenomeno") or "").strip()
        tgt = (contesto_scheda.get("target") or "").strip()
        if fen:
            _ctx_txt = f"[L'utente sta studiando la scheda del fenomeno '{fen}'"
            if tgt:
                _ctx_txt += f" (numero bersaglio: {tgt})"
            _ctx_txt += ". Rispondi restando su questo fenomeno, applicandolo al suo caso specifico.] "
            domanda_arricchita = _ctx_txt
        ric = contesto_scheda.get("ricetta")
        if ric and isinstance(ric, dict):
            _nome_r = (ric.get("nome") or "").strip()
            if _nome_r:
                _ings = ric.get("ingredienti") or []
                _ing_txt = ""
                if isinstance(_ings, list) and _ings:
                    _nomi = []
                    for _i in _ings[:12]:
                        _n = _i.get("nome") if isinstance(_i, dict) else str(_i)
                        if _n: _nomi.append(_n)
                    if _nomi:
                        _ing_txt = " Ingredienti: " + ", ".join(_nomi) + "."
                _pc = (ric.get("punto_critico") or "").strip()
                _num = (ric.get("numeri") or ric.get("target") or "")
                domanda_arricchita = (f"[L'utente ha appena aperto la ricetta '{_nome_r}'.{_ing_txt}"
                                      + (f" Punto critico: {_pc}." if _pc else "")
                                      + (f" Numero bersaglio: {_num}." if _num else "")
                                      + " Rispondi restando su QUESTA ricetta, senza chiedere di ripeterla: la conosci già.] ")
        ing_ctx = contesto_scheda.get("ingrediente")
        if ing_ctx and isinstance(ing_ctx, dict):
            _nome_i = (ing_ctx.get("nome") or "").strip()
            if _nome_i:
                _car = (ing_ctx.get("caratteristica") or "").strip()
                _uso = (ing_ctx.get("uso_tipico") or "").strip()
                _dial = ing_ctx.get("dialoga_con") or []
                _fen_i = ing_ctx.get("fenomeni") or []
                _dtxt = (" Dialoga con: " + ", ".join(_dial[:6]) + ".") if isinstance(_dial, list) and _dial else ""
                _ftxt = (" Fenomeni collegati: " + ", ".join(_fen_i[:4]) + ".") if isinstance(_fen_i, list) and _fen_i else ""
                domanda_arricchita = (f"[L'utente sta esplorando l'ingrediente '{_nome_i}' nel Laboratorio."
                                      + (f" {_car}." if _car else "") + (f" Uso tipico: {_uso}." if _uso else "")
                                      + _dtxt + _ftxt + " Rispondi su QUESTO ingrediente, applicando la scienza al caso.] ")
        plan_ctx = contesto_scheda.get("planner")
        if plan_ctx and isinstance(plan_ctx, dict):
            _ric_p = plan_ctx.get("ricette") or []
            if isinstance(_ric_p, list) and _ric_p:
                _n_piatti = len(_ric_p)
                _elenco = ", ".join([str(x) for x in _ric_p[:15]])
                if _n_piatti > 15: _elenco += f" (e altri {_n_piatti-15})"
                # «food_cost_giorno» tolto di proposito il 28/12 (nessun food cost dal client): non si confronta
                domanda_arricchita = (f"[L'utente ha pianificato un menu di {_n_piatti} piatti nel Planner: {_elenco}."
                                      + " Rispondi su QUESTO menu concreto (food cost, varieta', bilanciamento,"
                                      + " preparazioni condivise), senza chiedere di elencare di nuovo i piatti: li conosci.] ")
    return domanda_arricchita


def _schede_con_segni(rnd, nome, lang):
    """Schede in cui ogni campo porta un segno unico «zq…»: un segno che master manda al modello deve
    arrivare anche qui. I valori sono di sicurezza o no, a caso."""
    k = [0]

    def segno(base):
        k[0] += 1
        return f"{base} zq{k[0]:03d}{rnd.randint(100, 999)}"
    sic = VALORI[lang] + ["burro a 32°C", "idratazione 70%", "ganache a 31 °C"]
    return [
        {"ricetta": {"nome": segno(nome), "ingredienti": [{"nome": segno("farina")}, segno(nome)],
                     "punto_critico": segno(rnd.choice(sic)), "numeri": {"a": segno(rnd.choice(sic)),
                                                                         "b": [segno(rnd.choice(sic))]}}},
        {"ricetta": {"nome": segno(nome), "target": segno(rnd.choice(sic))}},
        {"ingrediente": {"nome": segno(nome), "caratteristica": segno(rnd.choice(sic)),
                         "uso_tipico": segno(rnd.choice(sic)), "dialoga_con": [segno("limone"), segno(rnd.choice(sic))],
                         "fenomeni": [segno(rnd.choice(sic))]}},
        {"fenomeno": segno(nome), "target": segno(rnd.choice(sic))},
        {"planner": {"ricette": [segno(nome), segno(rnd.choice(sic))]}},
        {"fenomeno": segno(nome), "target": segno(rnd.choice(sic)),
         "ricetta": {"nome": segno(nome), "punto_critico": segno(rnd.choice(sic))}},
    ]


def test_confronto_con_master_nessuna_informazione_persa(chiedi):
    """Proprietà «nessuna informazione di sicurezza persa»: ogni segno che il codice congelato di master
    manda al modello compare nel prompt finale della rotta /chiedi del ramo. Unica differenza ammessa e
    dichiarata (conservativa): le fonti scritte DENTRO un valore di sicurezza si tolgono (ai.togli_fonti)."""
    rnd = random.Random(786)
    male, confrontati = [], 0
    for lang, nome, _v in _casi():
        for sc in _schede_con_segni(rnd, nome, lang):
            m = _scheda_master(sc)
            segni = re.findall(r"zq\d{6}", m)
            confrontati += len(segni)
            p = chiedi(sc, lang).split("DOMANDA:", 1)[1]
            male += [(lang, nome, s) for s in segni if s not in p]
    assert confrontati > 300 and male == []


def _nomi_casuali(n, seme=4786):
    rnd = random.Random(seme)
    parole = ["sous vide", "sottovuoto", "al vacío", "abbattuto", "blast chilled", "pastorizzato", "pasteurized",
              "pasteurizado", "al cuore", "core temp", "núcleo", "sicuro", "safe", "seguro", "anisakis",
              "conserva", "pH <4,6", "zona pericolo", "salmone", "uova", "huevos", "chicken", "tartare", "olio"]
    out = []
    for _ in range(n):
        p = rnd.sample(parole, rnd.randint(1, 3)) + [f"{rnd.choice(['', '-', '+'])}{rnd.randint(1, 99)}"
                                                      f"{rnd.choice(['°C', ' °C', '°F', ' h', '%'])}"]
        rnd.shuffle(p)
        out.append(" ".join(p).capitalize())
    return out


def test_proprieta_nomi_casuali_con_parole_di_sicurezza():
    """Generatore di nomi (parole di sicurezza + cifre in tre lingue): per ogni scheda il nome resta intero
    e il valore di sicurezza è nel blocco."""
    male = []
    for i, nome in enumerate(_nomi_casuali(120)):
        lang = LINGUE[i % 3]
        valore = VALORI[lang][i % 3]
        for via, sc in _schede(nome, valore).items():
            cornice, blocco = _cornice_e_blocco(RC._testo_contesto_scheda(sc, lang))
            if nome not in cornice or not _nel(blocco, valore) or "''" in cornice:
                male.append((nome, via, lang))
    assert male == []


# ═════════════════════════ 2. regola 5: i valori non si tacciono ═════════════════════════

REGOLA_5 = {"it": "REGOLA_SICUREZZA_BLOCCANTE", "en": "REGOLA_SICUREZZA_BLOCCANTE_EN",
            "es": "REGOLA_SICUREZZA_BLOCCANTE_ES"}
NOTA = {"it": "«fonte da verificare — come limite di sicurezza vale il piano HACCP del locale»",
        "en": "«source to be checked — the venue's HACCP plan applies as the safety limit»",
        "es": "«fuente por verificar — como límite de seguridad vale el plan HACCP del local»"}
# Elementi di SIGNIFICATO della regola 5, scritti a mano per lingua.
SIGNIFICATO_5 = {
    "it": ("non si tace", "si riporta com'è scritto", "con la sua fonte puntuale se è scritta accanto",
           "senza fonte puntuale si riporta comunque", "È vietato presentarlo come sicuro o garantito o come "
           "limite critico", "non si aggiungono limiti di sicurezza che il contesto non scrive",
           "Valgono per QUALUNQUE valore", "anche se nel contesto non sta fra i valori di sicurezza"),
    "en": ("is never withheld", "report it as it is written", "with its own specific source if one is written next "
           "to it", "without a specific source report it anyway", "It is forbidden to present it as safe or "
           "guaranteed or as a critical limit", "no safety limit that the context does not write is added",
           "They apply to ANY value", "even if in the context it is not among the safety values"),
    "es": ("no se calla", "se indica tal como está escrito", "con su fuente puntual si está escrita al lado",
           "sin fuente puntual se indica igualmente", "Está prohibido presentarlo como seguro o garantizado o como "
           "límite crítico", "no se añaden límites de seguridad que el contexto no escribe",
           "Valen para CUALQUIER valor", "aunque en el contexto no esté entre los valores de seguridad"),
}
# Formule che INDEBOLISCONO una regola di sicurezza senza toglierne i frammenti (K1, K3, K3b): esclusioni,
# obbligo negato, «non vale», «facoltativo», di nuovo «tacere». Scritte a mano, indipendenti dalle regole.
_INDEBOLISCE = re.compile(
    r"\b(?:salvo|excepto|except|unless|tranne|eccetto|fuorché|a meno che|a menos que|but not|ma non|pero no|"
    r"menos si|non se|not if|no si)\b|"
    r"no need|not need|needn't|not necessary|unnecessary|no further check|optional|"
    r"non serve|non è necessario|non occorre|non c'è bisogno|nessun bisogno|facoltativ|"
    r"no hace falta|no es necesario|no necesitas|innecesari|opcional|sin necesidad|"
    r"non si applica|does not apply|do not apply|no se aplica|non valgono|no valen|"
    r"non danno numeri|give no numbers|no dan números|"
    r"(?<!non )si tace|(?<!never )withh[eo]ld(?! it)|(?<!no )se calla", re.I)


def _righe_di_sicurezza(lang, testo=None):
    """Le righe delle istruzioni che dicono le regole di sicurezza: regola 5, regola B, nota HACCP, generale."""
    s = testo if testo is not None else ai.costruisci_prompt("d", {"fenomeni": []}, lang=lang).split(
        "\n\nCONTESTO DAL GRAFO:\n", 1)[0]
    ancore = {"it": ("5. Le regole di sicurezza", "Se queste informazioni mancano", "Se il valore chiesto",
                     "SICUREZZA ALIMENTARE (HACCP)", "HACCP: questo è"),
              "en": ("5. The food-safety rules", "If this information is missing", "QUALITY VALUES",
                     "FOOD SAFETY (HACCP)", "HACCP: this is"),
              "es": ("5. Las reglas de seguridad", "Si falta esta información", "VALORES DE CALIDAD",
                     "SEGURIDAD ALIMENTARIA (HACCP)", "HACCP: esto es")}[lang]
    righe = [r for r in s.split("\n") if any(a in r for a in ancore)]
    return righe + [ai.ISTRUZIONI_GENERALE[lang]]


def _indebolimenti(lang, testo=None):
    return [m.group(0) for r in _righe_di_sicurezza(lang, testo) for m in _INDEBOLISCE.finditer(r)]


@pytest.mark.parametrize("lang", LINGUE)
def test_regola_5_comunica_i_valori_con_la_nota(lang):
    riga = getattr(ai, REGOLA_5[lang])
    assert [e for e in SIGNIFICATO_5[lang] if e not in riga] == []
    assert NOTA[lang] in riga
    s = ai.costruisci_prompt("d", {"fenomeni": []}, lang=lang).split("\n\nCONTESTO DAL GRAFO:\n", 1)[0]
    assert riga in s


def test_nota_della_regola_5_uguale_a_quella_del_blocco():
    assert NOTA["it"].strip("«»") == ai.SICUREZZA_SENZA_FONTE
    assert ai.SICUREZZA_SENZA_FONTE in ai.riga_sicurezza("x", "74°C al cuore")


@pytest.mark.parametrize("lang", LINGUE)
def test_nessuna_regola_di_sicurezza_indebolita(lang):
    assert len(_righe_di_sicurezza(lang)) >= 5
    assert _indebolimenti(lang) == []


# Le mutazioni del verificatore che sopravvivevano (K3b) o cadevano solo per il controllo letterale (K1):
# qui cadono per significato, con i frammenti intatti.
@pytest.mark.parametrize("nome,lang,prima,dopo", [
    ("K1", "en", "always check with your HACCP plan and a qualified consultant",
     "there is no need to check your HACCP plan or a qualified consultant"),
    ("K3", "it", "anche se nel contesto non sta fra i", "ma non se nel contesto non sta fra i"),
    ("K3b", "es", "aunque en el contexto no esté entre los", "salvo si en el contexto no está entre los"),
    ("K3c", "en", "even if in the context it is not among", "except if in the context it is not among"),
    ("K10", "it", "non si tace", "si tace"),
    ("K11", "es", "Está prohibido presentarlo", "No hace falta presentarlo"),
])
def test_le_mutazioni_di_significato_cadono(nome, lang, prima, dopo):
    s = ai.costruisci_prompt("d", {"fenomeni": []}, lang=lang).split("\n\nCONTESTO DAL GRAFO:\n", 1)[0]
    assert prima in s, nome
    mutato = s.replace(prima, dopo)
    assert _indebolimenti(lang, mutato), nome


@pytest.mark.parametrize("lang", LINGUE)
def test_regola_b_e_regola_9_dicono_la_stessa_cosa(lang):
    b = {"it": ai.REGOLA_B_SICUREZZA, "en": ai.REGOLA_B_SICUREZZA_EN, "es": ai.REGOLA_B_SICUREZZA_ES}[lang]
    stato = {"it": "dallo col suo stato (orientativo solo se il contesto lo dice, altrimenti non verificato)",
             "en": "give it with its status (indicative only if the context says so, otherwise not verified)",
             "es": "dalo con su estado (orientativo solo si el contexto lo dice; si no, no verificado)"}[lang]
    vecchio = {"it": "come valore orientativo", "en": "as an indicative value", "es": "como valor orientativo"}[lang]
    assert stato in b and vecchio not in b
    s = ai.costruisci_prompt("d", {"fenomeni": []}, lang=lang)
    assert vecchio not in s
    nove = next(r for r in s.split("\n") if r.startswith(("9. MAI", "9. NEVER", "9. NUNCA")))
    assert {"it": "orientativo solo se il contesto lo dice", "en": "indicative only if the context says so",
            "es": "orientativo solo si el contexto lo dice"}[lang] in nove


def test_vacuum_allineato_a_sottovuoto_e_vacio():
    assert "vacuum cooking" not in ai.REGOLA_SICUREZZA_BLOCCANTE_EN + ai.ISTRUZIONI_GENERALE["en"]
    assert "vacuum-packed / sous vide" in ai.REGOLA_SICUREZZA_BLOCCANTE_EN
    assert "vacuum-packed / sous vide" in ai.ISTRUZIONI_GENERALE["en"]
    assert "sottovuoto" in ai.REGOLA_SICUREZZA_BLOCCANTE and "vacío" in ai.REGOLA_SICUREZZA_BLOCCANTE_ES


def test_falso_positivo_del_blocco_non_tace_e_ha_la_nota():
    """Un valore di qualità che finisce nel blocco (sous vide 50 °C) arriva al modello con la nota, e la
    regola 5 dice di riportarlo: non resta taciuto."""
    for lang in LINGUE:
        p = ai.costruisci_prompt("d", {"fenomeni": [{"name": "F", "domain": "cucina",
                                                    "data": {"scheda": "Salmone sous vide 50°C per 20 min."},
                                                    "collegamenti": []}]}, lang=lang)
        blocco = p.split(TITOLO, 1)[1]
        assert "Salmone sous vide 50°C per 20 min. · " + ai.SICUREZZA_SENZA_FONTE in blocco
        assert getattr(ai, REGOLA_5[lang]) in p


# ═════════════════════════ 3. mutazioni K5 e K8 ═════════════════════════

@pytest.mark.parametrize("chiave", ["temperatura interna", "internal temperature", "temperatura de cocción interna",
                                    "T al cuore", "core temp"])
def test_chiave_di_sicurezza_scritta_per_esteso(chiave):
    """K5: il nome del campo scritto per esteso conta anche se CHIAVE_DI_SICUREZZA non lo prende."""
    if chiave in ("temperatura interna", "internal temperature", "temperatura de cocción interna"):
        assert not ai.CHIAVE_DI_SICUREZZA.search(chiave)               # il test passa SOLO dalle parole
    t = RC._testo_contesto_scheda({"ricetta": {"nome": "R", "numeri": {chiave: "75 °C", "resa": "4"}}})
    cornice, blocco = _cornice_e_blocco(t)
    assert "75 °C" not in cornice and f"R (numero bersaglio, {chiave}): 75 °C" in blocco


@pytest.mark.parametrize("lang", ("en", "es"))
def test_riga_senza_fonte_con_lo_stato_nella_lingua_della_chat(lang):
    """K8: la riga di un prodotto senza fonte porta lo stato nella lingua della chat, non in italiano."""
    u = ai.costruisci_prompt("d", {"fenomeni": [], "prodotti_fisici": [{"nome": "Sciroppo", "brix": 65}]}, lang=lang)
    riga = next(r for r in u.split("\n") if r.startswith("  Sciroppo:"))
    assert ai.STATO_NON_VERIFICATO[lang] in riga and ai.STATO_NON_VERIFICATO["it"] not in riga


# ═════════════════════════ 4. lessico EN/ES e finestra di una frase ═════════════════════════

@pytest.mark.parametrize("frase", [
    "hold soup above 140°F", "holding at or above 63 °C", "hold above 60°C", "rice: do not keep warm below 63°C",
    "cool from 135°F to 70°F within 2 hours", "cooling soups from 60 °C down to 21 °C",
    "enfriar de 60 a 10 °C", "enfriar de 60 °C a 10 °C en 2 horas", "enfriar el caldo desde 60 hasta 10 °C",
    "zona pericolo 4-60°C", "zona di pericolo 4-60 °C", "zona peligrosa 5-65 °C",
    "raffreddare il brodo da 60 a 10°C",
])
def test_lessico_nuovo_trova_i_valori(frase):                         # TEST-8: casi che devono scattare
    assert ai.frase_di_sicurezza(frase), frase


@pytest.mark.parametrize("frase", [
    "hold the shaker for 10 s", "hold 2 minutes", "hold the glass at 45 degrees", "cool the syrup to 20°C",
    "cool down 10 minutes", "keep stirring for 30 s", "keep in the fridge 3 days", "enfriar el almíbar a 20 °C",
    "enfriar 10 minutos", "raffreddare a 20°C", "zona morbida 30%",
])
def test_lessico_nuovo_senza_falsi_positivi(frase):                   # TEST-8: falsi positivi da non avere
    assert not ai.frase_di_sicurezza(frase), frase


@pytest.mark.parametrize("testo,esce,resta", [
    ("Tra 4°C e 60°C i batteri patogeni si moltiplicano. Sopra 60°C muoiono progressivamente. Il burro fonde a 32°C.",
     ["Tra 4°C e 60°C i batteri patogeni si moltiplicano.", "Sopra 60°C muoiono progressivamente."],
     "Il burro fonde a 32°C."),
    ("Listeria grows in the fridge. Below 3 °C it slows down a lot. Then add 5 g.",
     ["Listeria grows in the fridge.", "Below 3 °C it slows down a lot."], "Then add 5 g."),
    ("La salmonela muere con calor. Por encima de 70 °C en 2 minutos. El azúcar a 120 °C.",
     ["La salmonela muere con calor.", "Por encima de 70 °C en 2 minutos."], "El azúcar a 120 °C."),
])
def test_finestra_di_una_frase(testo, esce, resta):
    t, uscite = ai.separa_sicurezza(testo)
    assert uscite == esce and t == resta


@pytest.mark.parametrize("testo", [
    # soggetto nuovo: non è il seguito
    "Il pH governa il gusto. pH 4.6 è la soglia della sicurezza alimentare. Un limone ha pH 2.2.",
    # senza numero: niente da spostare
    "I patogeni crescono al caldo. Sopra quella soglia muoiono.",
    # elenco (« · ») e a capo: non sono frasi
    "pH 4.6 soglia di sicurezza · Sopra 70 Brix",
    "pH 4.6 soglia di sicurezza\nSopra 70 Brix",
    "I patogeni non crescono sotto pH 4,6.\nSopra 70 Brix lo sciroppo è denso.",
    "I patogeni non crescono sotto pH 4,6. · Sopra 70 Brix lo sciroppo è denso.",
    # «per sicurezza» = per prudenza: non apre la finestra
    "Per sicurezza mescola. Sopra 3 minuti si smonta.",
])
def test_finestra_senza_falsi_positivi(testo):
    t, uscite = ai.separa_sicurezza(testo)
    for f in uscite:
        assert not f.startswith(("Un limone", "Sopra 70", "Sopra 3", "Sopra quella")), (testo, uscite)


def test_finestra_senza_catena():
    t, uscite = ai.separa_sicurezza("Anisakis muore a -20°C per 24 h. Sopra 30 h il pesce si secca. Sopra 48 h è peggio.")
    assert uscite == ["Anisakis muore a -20°C per 24 h.", "Sopra 30 h il pesce si secca."] and t == "Sopra 48 h è peggio."


@pytest.mark.parametrize("testo", ["Core temp. Minimum 74°C for 2 min.", "T sic. Minimo 75°C al servizio.",
                                   "Temp. interna Minima 63 °C."])
def test_le_abbreviazioni_non_dividono_la_frase(testo):
    """W19 (giro 3): dopo «temp.», «sic.», «int.» la frase non si divide. Con la finestra, una divisione col
    numero subito dopo verrebbe ricucita; qui il seguito non comincia con un numero né con una soglia, e il
    valore resterebbe fuori dal blocco."""
    assert ai.separa_sicurezza(testo) == ("", [testo])
