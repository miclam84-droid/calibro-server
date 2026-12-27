# ============================================================
# routes/pwa.py — pagine PWA e endpoint di servizio.
# Route spostate da app.py senza modifiche di comportamento
# (@app.route -> @bp.route). Dipende solo da flask + db.
# ============================================================
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
from flask import Blueprint, render_template, jsonify, request, redirect
import os as _os, time as _time
# versione build per cache-busting dei moduli lazy (Railway espone il commit, fallback a timestamp d'avvio)
_BUILD_VER = (_os.environ.get("RAILWAY_GIT_COMMIT_SHA") or _os.environ.get("RAILWAY_DEPLOYMENT_ID") or str(int(_time.time())))[:12]
import time

from db import carica_grafo

bp = Blueprint("pwa", __name__)


@bp.route("/")
def landing():
    """LP1 — Landing page pubblica. Il CTA porta a /app."""
    return render_template("landing.html")

@bp.route("/help")
def help_page():
    """Pagina help pubblica."""
    return render_template("help.html")

@bp.route("/app")
def home():
    """SWITCHOVER (25/10): /app è ora il frontend nuovo (design congelato matter3).
    Redirect al nuovo hub /nuovo. Il vecchio index.html resta su disco per rollback:
    per ripristinarlo basta rimettere qui il render di 'index.html'."""
    return redirect("/nuovo")

@bp.route("/app2")
def home2():
    """SWITCHOVER (25/10): anche /app2 (vecchia iterazione index2.html) redirige al nuovo hub.
    index2.html resta su disco per rollback."""
    return redirect("/nuovo")

@bp.route("/scopri")
@bp.route("/scopri/<ing>")
def scopri(ing=None):
    """BONIFICA (25/10): /scopri (matter2) è superato da /scopri-nuovo (matter3, il
    grafo vero cablato a /v1/criteri). Redirect per non perdere vecchi link;
    il template scopri.html è stato rimosso. L'ingrediente viene conservato."""
    return redirect("/scopri-nuovo/" + ing if ing else "/scopri-nuovo")

@bp.route("/ingrediente/<path:nome>")
def scheda_ingrediente(nome):
    """FUSIONE (Costituzione ART.5 #419): un ingrediente apre UN laboratorio, non due
    pagine. /ingrediente ora reindirizza a /lab/<nome>, la pagina-laboratorio v5 che
    fonde identità + profilo sensoriale (readout) + "Cosa ci fai". Redirect 301 per
    non perdere i vecchi link. La vecchia scheda-nuovo.html resta come storico."""
    from flask import redirect
    from urllib.parse import quote
    # <path:> e quote: un nome con «/» (es. «Mont d'Or / Vacherin du Haut-Doubs») non finisce
    # piu' in 404 e arriva intero a /lab/<path:...> (collaudo 22-12).
    return redirect("/lab/" + quote(nome, safe=""), code=301)

@bp.route("/banco")
@bp.route("/banco/cocktail")
def banco_cocktail():
    """FRONTEND-2.0 — Banco: calcolatore cocktail (diluizione/gradazione; diluizione per tecnica orientativa, regole_uniche).
    Cablato a /v1/motore/cocktail. Pagina nuova e isolata: non tocca /app né /app2."""
    from flask import make_response
    resp = make_response(render_template("banco-cocktail-nuovo.html"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@bp.route("/banco/creativita")
def banco_creativita():
    """FRONTEND-2.0 — Banco: Creatività bar (canovaccio del barman per distillato).
    Riporta in luce il motore /v1/creativita-bar/<spirito>, la cui UI era rimasta nel
    vecchio frontend (matter.js) ed era sepolta dallo switchover del 25/10.
    Pagina nuova e isolata: non tocca /app né /app2."""
    from flask import make_response
    resp = make_response(render_template("creativita-bar-nuovo.html"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@bp.route("/banco/panificazione")
def banco_panificazione():
    """FRONTEND-2.0 — Banco: calcolatore panificazione (dosi, temp acqua, tabella di marcia a ritroso).
    Cablato a /v1/motore/panificazione (motore Hamelman). Pagina nuova e isolata: non tocca /app né /app2."""
    from flask import make_response
    resp = make_response(render_template("banco-panificazione-nuovo.html"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@bp.route("/banco/calcolatori")
def banco_calcolatori():
    """FRONTEND-2.0 — Banco: i calcolatori deterministici (idratazione, estrazione caffè, Q10,
    sour, teglie, Brix, resa, temp vino…). Cablati a POST /calcola (motore, nessuna AI)."""
    from flask import make_response
    resp = make_response(render_template("banco-calcolatori.html"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@bp.route("/banco/food-cost")
def banco_food_cost():
    """PR food-cost-piatto — Food cost di un piatto per tutti (anche un utente nuovo, senza ricette):
    righe ingrediente (quantità, prezzo €/kg €/l €/pezzo, scarto %), porzioni, prezzo di vendita con
    IVA dichiarata. Conto su POST /calcola (motore.food_cost_piatto, nessuna AI); prezzi proposti dal
    tuo listino (/v1/listino) se c'è; salvataggio nel Quaderno (/v1/quaderno2/salva)."""
    from flask import make_response
    resp = make_response(render_template("banco-food-cost.html"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@bp.route("/banco/profilo")
def banco_profilo_page():
    """MEMORIA DEL BANCO — il Profilo Tecnico dell'utente: registra una misura (Mirino, 1 tap)
    e vedi le tue medie per fenomeno. Cablato a POST /v1/banco/salva + GET /v1/banco/profilo.
    Identità senza login via X-Device-Id (UUID in localStorage), si fonde nell'account al login."""
    from flask import make_response
    resp = make_response(render_template("banco-profilo.html"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

def _scheda_esiste(slug):
    """La scheda esiste? Stessa ricerca di /v1/scheda-scienza (id esatto o nome che la
    contiene, solo Fenomeno/Tecnica). True/False; None se il DB non risponde. Solo lettura."""
    try:
        from db import carica_grafo
        righe = carica_grafo().execute(
            "SELECT id FROM nodes WHERE (id=? OR LOWER(name) LIKE LOWER(?)) AND type IN ('Fenomeno','Tecnica') LIMIT 1",
            (slug, f"%{slug}%")).fetchall()
        return bool(righe)
    except Exception:
        return None


def _elenco_noscript():
    """Elenco minimo (slug, nome) per chi apre /scienza senza JavaScript: stessi nodi e stesso
    ordine di /v1/schede-scienza (Fenomeno/Tecnica, per nome, max 500). Solo lettura; [] se il
    DB non risponde (la pagina resta quella di sempre)."""
    try:
        from db import carica_grafo
        righe = carica_grafo().execute(
            "SELECT id, name FROM nodes WHERE type IN ('Fenomeno','Tecnica') ORDER BY name LIMIT 500").fetchall()
        def _c(r, key, idx): return r[key] if hasattr(r, "keys") else r[idx]
        return [{"slug": _c(r, "id", 0), "nome": _c(r, "name", 1)} for r in righe]
    except Exception:
        return []


@bp.route("/scienza")
@bp.route("/scienza/<path:slug>")
def scienza_page(slug=None):
    """SCHEDE SCIENZA — i 355 fenomeni/tecniche del grafo, finora raggiungibili solo via JSON.
    Lista per disciplina a /scienza; dettaglio a /scienza/<slug>. Cablato a /v1/schede-scienza
    e /v1/scheda-scienza/<slug>. Stessa pagina serve entrambi (routing lato client).
    Scheda inesistente: stessa pagina (mostra «Scheda non trovata» con ricerca) ma HTTP 404
    (audit 19/12); se il DB non risponde resta 200."""
    from flask import make_response
    stato = 404 if (slug and _scheda_esiste(slug) is False) else 200
    elenco = [] if slug else _elenco_noscript()   # solo l'elenco ha il ripiego senza JS
    resp = make_response(render_template("scienza.html", elenco_noscript=elenco), stato)
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@bp.route("/esperimenti")
def esperimenti_page():
    """IMPARA · PROVALO — ciclo esperimento→Quaderno: scegli un fenomeno provabile, vedi
    l'esperimento pratico, segnalo come fatto (esito+nota). Cablato a /v1/esperimento/<id>,
    POST /v1/esperimento/completa, GET /v1/esperimento/miei. Identità via X-Device-Id."""
    from flask import make_response
    resp = make_response(render_template("esperimenti.html"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@bp.route("/banco/conversioni")
def banco_conversioni_page():
    """BANCO — conversioni deterministiche: densità (g↔ml, i liquidi non pesano 1,0) e
    calo peso (crudo→cotto). Cablato a /v1/converti-quantita + /v1/calo-peso + /v1/quantita/tabelle.
    Valori di riferimento dichiarati, correggibili al banco."""
    from flask import make_response
    resp = make_response(render_template("banco-conversioni.html"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

@bp.route("/biodiversita")
@bp.route("/atlante")
def biodiversita():
    """FRONTEND-2.0 — Atlante della biodiversità: territori nord→sud, ogni regione si apre
    e rivela le sue varietà a rischio (Presìdi/DOP/IGP). Cablato dal vivo a
    /v1/biodiversita/regioni + /v1/biodiversita/regione/<x>. Lo stato di scoperta
    è solo nel browser (localStorage), per-dispositivo. Pagina nuova e isolata."""
    from flask import make_response
    resp = make_response(render_template("biodiversita-nuovo.html"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp

_FOTO_ING_CACHE = {}  # {nome_lower: {"dato":{...}, "t":epoch}} — cache in memoria, niente scrittura sul grafo
_FOTO_EMPTY_TTL = 3 * 3600  # un "niente foto" si RIPROVA dopo 3h: Pexels puo' fallire per quota o transitorio,
                            # e non vogliamo che un buco temporaneo blanchi per sempre un ingrediente.

def _foto_resp(dato):
    r = jsonify(dato)
    r.headers["Cache-Control"] = "public, max-age=86400"
    return r

@bp.route("/v1/foto-ingrediente/<path:nome>")
def foto_ingrediente(nome):
    """Foto ON-DEMAND per la scheda ingrediente (Atlante). Pesca da stock
    (Pexels/Unsplash/Pixabay/Wikimedia) con attribuzione; cache in memoria.
    Nessuna scrittura sul grafo. Se non trova nulla di pertinente torna url:null,
    così la scheda NON mostra una foto sbagliata (onestà: meglio niente)."""
    chiave = (nome or "").strip().lower()
    if not chiave:
        return _foto_resp({"url": None})
    import time as _t
    hit = _FOTO_ING_CACHE.get(chiave)
    if hit and (hit["dato"].get("url") or (_t.time() - hit["t"]) < _FOTO_EMPTY_TTL):
        return _foto_resp(hit["dato"])  # successo: per sempre; vuoto: solo finche' non scade il TTL
    res = None
    try:
        from immagini import cerca_immagine_ingrediente
        res = cerca_immagine_ingrediente(chiave)
    except Exception:
        res = None
    if res and res.get("url"):
        dato = {"url": res.get("url"), "autore": res.get("autore", ""),
                "fonte_nome": res.get("fonte_nome", ""), "match": res.get("match", "")}
    else:
        dato = {"url": None}
    _FOTO_ING_CACHE[chiave] = {"dato": dato, "t": _t.time()}
    return _foto_resp(dato)

@bp.route("/admin/tassonomia")
def admin_tassonomia():
    """FRONTEND-2.0 — pannello admin 'Tassonomia': classifica gli ingredienti da Wikidata (CC0)
    a blocchi, col clic. Gate: controllo admin centrale (header X-Admin-Secret o sessione admin). La scrittura parte dal browser admin."""
    import os as _os, hmac as _hmac
    from flask import make_response
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return _aa.vai_ad_accesso()
    resp = make_response(render_template("tassonomia.html"))
    resp.headers["Cache-Control"] = "no-store"
    return resp

@bp.route("/admin/copertura")
def admin_copertura():
    """FRONTEND-2.0 — pannello admin 'Copertura gusto': rivedi i derivati USDA e scrivi col clic.
    Gate: controllo admin centrale (header X-Admin-Secret o sessione admin). La scrittura parte dal browser admin."""
    import os as _os, hmac as _hmac
    from flask import make_response
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return _aa.vai_ad_accesso()
    resp = make_response(render_template("copertura.html"))
    resp.headers["Cache-Control"] = "no-store"
    return resp

@bp.route("/manifest.json")
def manifest():
    """PWA manifest."""
    from flask import send_from_directory
    return send_from_directory("static", "manifest.json", mimetype="application/manifest+json")

@bp.route("/sw.js")
def service_worker():
    """PWA Service Worker."""
    from flask import send_from_directory
    resp = send_from_directory("static", "sw.js", mimetype="application/javascript")
    resp.headers["Service-Worker-Allowed"] = "/"
    return resp

@bp.route("/.well-known/assetlinks.json")
def assetlinks():
    """Google Play TWA — Digital Asset Links. 
    Sostituire package_name e sha256 con i valori reali prima del deploy su Play Store."""
    return jsonify([{
        "relation": ["delegate_permission/common.handle_all_urls"],
        "target": {
            "namespace": "android_app",
            "package_name": "com.matterlab.app",
            "sha256_cert_fingerprints": ["SOSTITUIRE_CON_SHA256_DEL_KEYSTORE"]
        }
    }])

@bp.route("/favicon.ico")
def favicon():
    """Evita il 404 di /favicon.ico su ogni pagina (errore console Lighthouse):
    il browser lo richiede sempre, lo reindirizziamo all'icona PWA esistente."""
    return redirect("/static/icons/icon-96.png", code=302)


@bp.route("/apple-touch-icon.png")
@bp.route("/apple-touch-icon-precomposed.png")
def apple_touch_icon():
    return redirect("/static/icons/icon-152.png", code=302)


@bp.route("/health")
def health():
    """IN3 — Endpoint per monitoring (UptimeRobot punta qui).
    Verifica che Flask risponda E che Postgres sia raggiungibile."""
    try:
        db = carica_grafo()
        r = db.execute("SELECT count(*) as n FROM nodes").fetchone()
        nodi = r["n"] if r else 0
        return jsonify({"status": "ok", "nodi": nodi, "ts": time.time()})
    except Exception as e:
        return jsonify({"status": "error", "detail": _testo_errore(e)}), 500

@bp.route("/health/check")
def health_check():
    """Health ESTESO per osservabilità: DB, provider AI, conteggi chiave.
    Protetto da chiave (auth: header X-Admin-Secret o sessione admin) perché espone dettagli interni.
    Un solo colpo d'occhio sullo stato del sistema per un founder solo."""
    import os as _os, hmac as _hmac
    import admin_auth as _aa
    if not _aa.admin_ok(request):
        return jsonify({"errore": "non autorizzato"}), 403
    stato = {"ts": time.time(), "componenti": {}}
    problemi = []
    # 1) DB + latenza
    try:
        _t0 = time.time()
        db = carica_grafo()
        r = db.execute("SELECT count(*) as n FROM nodes").fetchone()
        lat = round((time.time() - _t0) * 1000, 1)
        stato["componenti"]["db"] = {"ok": True, "latenza_ms": lat, "nodi": r["n"] if r else 0}
        if lat > 2000:
            problemi.append(f"DB lento ({lat}ms)")
    except Exception as e:
        stato["componenti"]["db"] = {"ok": False, "errore": _testo_errore(e)}
        problemi.append("DB non raggiungibile")
    # 2) provider AI configurati (presenza chiavi, non chiamate — per non spendere)
    for prov, env in [("anthropic", "ANTHROPIC_API_KEY"), ("openai", "OPENAI_API_KEY"),
                      ("mistral", "MISTRAL_API_KEY"), ("gemini", "GEMINI_API_KEY")]:
        ok = bool(_os.environ.get(env))
        stato["componenti"][prov] = {"configurato": ok}
        if not ok:
            problemi.append(f"{prov} senza chiave")
    # 3) conteggi chiave (per accorgersi se il DB si svuota)
    try:
        db = carica_grafo()
        fen = db.execute("SELECT count(*) as n FROM nodes WHERE type='Fenomeno'").fetchone()
        ric = db.execute("SELECT count(*) as n FROM ricette").fetchone()
        stato["componenti"]["contenuti"] = {
            "fenomeni": fen["n"] if fen else 0, "ricette": ric["n"] if ric else 0}
        if (fen["n"] if fen else 0) < 100:
            problemi.append("pochi fenomeni nel DB")
    except Exception:
        pass
    stato["status"] = "ok" if not problemi else "degradato"
    stato["problemi"] = problemi
    return jsonify(stato), (200 if not problemi else 503)


@bp.route("/static/sw.js")
def sw():
    """IN5 — Serve il service worker dalla cartella static."""
    import pathlib
    sw_path = pathlib.Path(__file__).parent / "static" / "sw.js"
    if sw_path.exists():
        return sw_path.read_text(), 200, {
            'Content-Type': 'application/javascript',
            'Service-Worker-Allowed': '/'
        }
    return '', 404
