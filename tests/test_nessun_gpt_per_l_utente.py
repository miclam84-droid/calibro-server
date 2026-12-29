"""Test-guardia: nessun testo per l'utente da GPT o da altri fornitori non collaudati.

Decisione del titolare (29/12 14:40, PR #877 secondo giro): «togli GPT da tutto ciò che parla all'utente».
Nessun testo che l'utente vede (chat, traduzioni, nomi, menu, food cost, diagnosi, simulazioni, assistente
generale, foto, multimodale) può venire da GPT, Mistral o Gemini.

Il test scorre il codice (AST, niente esecuzione) e costruisce, per ogni funzione di primo livello di ogni modulo
del progetto, l'insieme delle funzioni che può chiamare (anche fra moduli: «from X import f», «import X as A» e
«A.f», anche dentro le funzioni). Una funzione è «contaminata» se può arrivare a ai_gateway._gpt_chat,
ai_gateway._mistral_call o ai_gateway._gemini_call, oppure se scrive da sé un indirizzo di chat di quei
fornitori (api.openai.com/v1/chat/completions o /v1/responses, api.mistral.ai, generativelanguage.googleapis).
Fallisce se una funzione contaminata sta fuori da:
- gli adattatori stessi in ai_gateway;
- gli strumenti admin dietro la chiave admin (routes/admin.py, routes/admin_migrazioni.py): generano contenuti
  del grafo su comando del titolare, non parlano all'utente in tempo reale (dichiarati nella PR);
- gli script offline build_*.py (non girano nel server).
In più, dentro ai_gateway, l'elenco di chi usa OpenAI è CHIUSO: solo trascrizione della voce, embeddings,
moderazione, sintesi vocale e la lettura delle foto delle schede (route_vision: dati estratti, mai mostrati come
testo libero; dichiarata, si sposta su Claude con LETTURA_FOTO_SCHEDE=claude dopo il collaudo con foto vere).

PR chat-seguito-877 (verifica finale #877, P2-1): l'«Analisi foto» di /v1/vision mostrava all'utente il testo di
gpt-4o-mini, e questa guardia non lo vedeva (route_vision chiama OpenAI con «chat/completions» via _openai_call,
non con l'indirizzo intero né con _gpt_chat). Ora c'è una seconda guardia: le funzioni che producono TESTO LIBERO
per l'utente (TESTO_LIBERO_PER_L_UTENTE, /v1/vision compresa) non possono arrivare a NESSUNA funzione che tocca
OpenAI (_openai_call, l'indirizzo api.openai.com, l'SDK openai). Statica (TEST-5): regressione, non prova
esaustiva."""
import ast
from pathlib import Path

RADICE = Path(__file__).resolve().parent.parent
ADATTATORI_NON_COLLAUDATI = {("ai_gateway", "_gpt_chat"), ("ai_gateway", "_mistral_call"),
                             ("ai_gateway", "_gemini_call")}
INDIRIZZI_VIETATI = ("api.openai.com/v1/chat/completions", "api.openai.com/v1/responses", "api.mistral.ai",
                     "generativelanguage.googleapis")
MODULI_ADMIN = {"routes.admin", "routes.admin_migrazioni"}
# ai_gateway: le sole funzioni che possono toccare OpenAI (diretto o via _openai_call), con il motivo
OPENAI_AMMESSO = {
    "_openai_call": "trasporto",
    "_gpt_chat": "adattatore: solo strumenti admin",
    "route_embeddings": "embeddings: non scrive testo",
    "route_stt": "trascrizione della voce: non scrive testo",
    "route_moderation": "moderazione: non scrive testo",
    "tts_openai": "sintesi vocale di un testo già scritto da Claude: non scrive testo",
    "route_vision": "lettura foto delle schede (dati estratti, mai testo libero per l'utente): su OpenAI per ora, "
                    "dichiarata; LETTURA_FOTO_SCHEDE=claude la sposta su Claude dopo il collaudo con foto vere",
}


def _moduli():
    out = {}
    for p in RADICE.rglob("*.py"):
        rel = p.relative_to(RADICE)
        if rel.parts[0] in ("tests", ".git", "node_modules", ".venv", "venv") or "worktrees" in rel.parts:
            continue
        nome = ".".join(rel.with_suffix("").parts)
        try:
            out[nome] = ast.parse(p.read_text(encoding="utf-8"))
        except (SyntaxError, UnicodeDecodeError):
            continue
    return out


def _funzioni(alb):
    """Funzioni di primo livello e metodi delle classi di primo livello: {nome: nodo}."""
    out = {}
    for n in alb.body:
        if isinstance(n, (ast.FunctionDef, ast.AsyncFunctionDef)):
            out[n.name] = n
        elif isinstance(n, ast.ClassDef):
            for m in n.body:
                if isinstance(m, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    out[f"{n.name}.{m.name}"] = m
    return out


def _alias(alb_o_nodo):
    """Alias di import visibili in un albero (modulo o funzione): {alias: ("mod", modulo) | ("da", modulo, nome)}."""
    al = {}
    for n in ast.walk(alb_o_nodo):
        if isinstance(n, ast.Import):
            for a in n.names:
                al[a.asname or a.name.split(".")[0]] = ("mod", a.name if a.asname else a.name.split(".")[0])
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            for a in n.names:
                al[a.asname or a.name] = ("da", n.module, a.name)
    return al


def _riferimenti(nodo, modulo, al_modulo, nomi_modulo):
    """Le funzioni (modulo, nome) a cui il nodo fa riferimento, più le stringhe che contiene."""
    al = dict(al_modulo)
    al.update(_alias(nodo))
    rif, stringhe = set(), []
    for n in ast.walk(nodo):
        if isinstance(n, ast.Name):
            a = al.get(n.id)
            if a and a[0] == "da":
                rif.add((a[1], a[2]))
            elif n.id in nomi_modulo:
                rif.add((modulo, n.id))
        elif isinstance(n, ast.Attribute) and isinstance(n.value, ast.Name):
            a = al.get(n.value.id)
            if a and a[0] == "mod":
                rif.add((a[1], n.attr))
            elif a and a[0] == "da":
                rif.add((f"{a[1]}.{a[2]}", n.attr))       # from routes import chat → chat.f
        elif isinstance(n, ast.Constant) and isinstance(n.value, str):
            stringhe.append(n.value)
        elif isinstance(n, ast.ImportFrom) and n.module and n.level == 0:
            for a in n.names:
                rif.add((n.module, a.name))
    return rif, stringhe


def _contaminate(moduli, base_iniziale=None, indirizzi=INDIRIZZI_VIETATI, nomi_vietati=()):
    """(contaminate, grafo). `base_iniziale`: le funzioni di partenza (default gli adattatori non collaudati);
    `indirizzi`: stringhe che contaminano chi le scrive; `nomi_vietati`: nomi (variabili, moduli importati) che
    contaminano chi li usa."""
    grafo = {}
    base = set(ADATTATORI_NON_COLLAUDATI if base_iniziale is None else base_iniziale)
    for mod, alb in moduli.items():
        funz = _funzioni(alb)
        al = _alias(alb)
        for nome, nodo in funz.items():
            rif, stringhe = _riferimenti(nodo, mod, al, set(funz))
            grafo[(mod, nome)] = rif
            if any(v in s for s in stringhe for v in indirizzi):
                base.add((mod, nome))
            if nomi_vietati and _usa_nomi(nodo, nomi_vietati):
                base.add((mod, nome))
    cont = set(base)
    cambiato = True
    while cambiato:
        cambiato = False
        for f, rif in grafo.items():
            if f not in cont and rif & cont:
                cont.add(f)
                cambiato = True
    return cont, grafo


def _usa_nomi(nodo, nomi):
    """True se il nodo usa uno dei nomi (Name, attributo di primo livello o modulo importato)."""
    for n in ast.walk(nodo):
        if isinstance(n, ast.Name) and n.id in nomi:
            return True
        if isinstance(n, ast.Import) and any(a.name.split(".")[0] in nomi for a in n.names):
            return True
        if isinstance(n, ast.ImportFrom) and n.module and n.module.split(".")[0] in nomi:
            return True
    return False


# Funzioni che producono TESTO LIBERO mostrato all'utente: non devono arrivare a OpenAI per nessuna strada.
TESTO_LIBERO_PER_L_UTENTE = [
    ("routes.api", "vision"), ("ai_gateway", "route_analisi_foto"), ("ai", "istruzioni_analisi_foto"),
    ("ai_gateway", "route_chat"), ("ai_gateway", "_continuazione_route_chat"), ("ai_gateway", "giro_mai_vuoto"),
    ("ai_gateway", "route_fast"), ("ai_gateway", "route_quality"), ("ai_gateway", "route_free"),
    ("ai", "chiedi_mistral"), ("adattatori", "ad_generale"), ("adattatori", "flusso_scienza"),
    ("routes.api", "assistente_galileo"), ("routes.api", "diagnosi_interattiva"), ("routes.api", "composer_simula"),
]


def _raggiungono_openai(moduli):
    """Le funzioni che possono arrivare a OpenAI: _openai_call, chi usa _OPENAI_URL, l'SDK openai o scrive
    l'indirizzo api.openai.com, e chi le chiama (anche fra moduli)."""
    return _contaminate(moduli, base_iniziale={("ai_gateway", "_openai_call")}, indirizzi=("api.openai.com",),
                        nomi_vietati=("_OPENAI_URL", "openai"))


def test_testo_libero_per_l_utente_non_arriva_a_openai():
    """/v1/vision («Analisi foto», chat e Causa) e le altre funzioni che scrivono testo per l'utente: nessuna
    strada verso OpenAI (prima /v1/vision → route_vision → _openai_call, gpt-4o-mini mostrato così com'era)."""
    cont, grafo = _raggiungono_openai(_moduli())
    for f in TESTO_LIBERO_PER_L_UTENTE:
        assert f in grafo, f"funzione sparita o rinominata: {f}"
        assert f not in cont, f"testo per l'utente che può arrivare a OpenAI: {f[0]}.{f[1]}"


def test_la_guardia_openai_vede_davvero_le_chiamate():
    """La seconda guardia prova qualcosa solo se vede le strade vere verso OpenAI: la lettura delle schede
    (dichiarata) e le funzioni finte che usano _openai_call, l'SDK o l'indirizzo risultano raggiunte."""
    moduli = _moduli()
    moduli["modulo_finto"] = ast.parse(
        "import ai_gateway as GW\n"
        "def via_gateway(p):\n    return GW._openai_call('chat/completions', {})\n"
        "def via_sdk(p):\n    import openai\n    return openai\n"
        "def via_url(p):\n    return 'https://api.openai.com/v1/chat/completions'\n"
        "def di_seguito(p):\n    return via_gateway(p)\n")
    cont, _ = _raggiungono_openai(moduli)
    assert {("ai_gateway", "route_vision"), ("foto", "analizza_foto"), ("routes.api", "riconosci_ingredienti"),
            ("routes.api", "chat_multimodale")} <= cont                  # lettura delle schede: dichiarata
    assert {("modulo_finto", n) for n in ("via_gateway", "via_sdk", "via_url", "di_seguito")} <= cont


def _ammessa(f):
    mod, nome = f
    return f in ADATTATORI_NON_COLLAUDATI or mod in MODULI_ADMIN or mod.split(".")[-1].startswith("build_")


def test_nessuna_funzione_per_l_utente_puo_chiamare_gpt_mistral_o_gemini():
    moduli = _moduli()
    cont, _ = _contaminate(moduli)
    fuori = sorted(f"{m}.{n}" for m, n in cont if not _ammessa((m, n)))
    assert fuori == [], ("funzioni che producono testo per l'utente e possono chiamare GPT, Mistral o Gemini "
                         "(decisione del titolare 29/12 14:40): " + ", ".join(fuori))


def test_la_guardia_vede_davvero_le_chiamate():
    """Il test sopra prova qualcosa solo se il grafo vede le chiamate vere: gli strumenti admin che usano GPT
    risultano contaminati, e una funzione finta che chiama GW._gpt_chat o un indirizzo vietato pure."""
    moduli = _moduli()
    cont, grafo = _contaminate(moduli)
    assert ("routes.admin", "admin_test_provider") in cont          # GW._gpt_chat e GW._mistral_call
    assert ("routes.admin", "_ricerca_web_openai") in cont          # api.openai.com/v1/responses
    assert ("ai_gateway", "route_chat") in grafo and ("ai_gateway", "route_fast") in grafo
    finto = ast.parse("import ai_gateway as GW\n"
                      "def risposta_finta(p):\n    return GW._gpt_chat(p)\n"
                      "def passa_di_qui(p):\n    return risposta_finta(p)\n"
                      "def diretta(p):\n    u = 'https://api.openai.com/v1/chat/completions'\n    return u\n")
    moduli["modulo_finto"] = finto
    cont2, _ = _contaminate(moduli)
    assert {("modulo_finto", "risposta_finta"), ("modulo_finto", "passa_di_qui"),
            ("modulo_finto", "diretta")} <= cont2


def test_elenco_chiuso_di_chi_usa_openai_nel_gateway():
    alb = ast.parse((RADICE / "ai_gateway.py").read_text(encoding="utf-8"))
    funz = _funzioni(alb)
    usa = set()
    for nome, nodo in funz.items():
        nomi = {n.id for n in ast.walk(nodo) if isinstance(n, ast.Name)}
        if nomi & {"_openai_call", "_OPENAI_URL"} or nome == "_openai_call":
            usa.add(nome)
    assert usa == set(OPENAI_AMMESSO), sorted(usa ^ set(OPENAI_AMMESSO))


def test_route_della_chat_e_dei_testi_non_raggiungono_gli_adattatori():
    """Esplicito per le route che il titolare ha nominato: route_chat, route_fast, route_quality, route_free e gli
    alias storici (compat_*) non possono arrivare a _gpt_chat, _mistral_call o _gemini_call."""
    cont, _ = _contaminate(_moduli())
    for nome in ("route_chat", "_continuazione_route_chat", "route_fast", "route_quality", "route_free",
                 "compat_anthropic_raw", "compat_haiku_raw", "compat_mistral_raw", "giro_mai_vuoto"):
        assert ("ai_gateway", nome) not in cont, nome
    for f in (("ai", "chiedi_mistral"), ("ai", "_mistral_raw"), ("ai", "_haiku_raw"), ("traduzioni", "traduci"),
              ("adattatori", "ad_generale"), ("adattatori", "ad_web"), ("adattatori", "flusso_scienza"),
              ("routes.api", "assistente_galileo"), ("routes.api", "diagnosi_interattiva"),
              ("routes.api", "composer_simula"), ("routes.api", "chat_multimodale"), ("foto", "analizza_foto")):
        assert f not in cont, f
