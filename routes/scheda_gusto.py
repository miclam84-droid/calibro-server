# ============================================================
# SCHEDA GUSTO — vetrina visibile del profilo sensoriale di un ingrediente
# Due parti:
#  1) /v1/profilo-gusto/<nome>  -> JSON: {nome, proprieta, proprieta_meta} letto dal nodo
#  2) /scheda-gusto/<nome>      -> pagina (design congelato) che lo rende con badge di provenienza
# Grammatica (SPEC-DESIGN): provenienza visibile per asse (derivato/stimato/non mappato),
# "non mappato" MAI sostituito con zero. derivato = verde pieno; stimato = ocra desaturato.
# ============================================================
import os
import json

from flask import Blueprint, jsonify, Response, redirect, request

bp_scheda = Blueprint("scheda_gusto", __name__)

ASSI = ["dolce", "salato", "acido", "amaro", "umami", "grasso", "corposita",
        "croccante", "astringente", "piccante", "termico", "aroma_fresco",
        "aroma_caldo", "effervescenza", "fermentato", "alcolico"]


@bp_scheda.route("/v1/profilo-gusto/<path:nome>", methods=["GET"])
def profilo_gusto(nome):
    import psycopg2
    lang = request.args.get("lang", "it")  # note d'asse localizzate (EN/ES); IT invariato
    dburl = os.environ.get("DATABASE_URL")
    if not dburl:
        return jsonify({"errore": "no db"}), 400
    conn = None
    try:
        conn = psycopg2.connect(dburl)
        cur = conn.cursor()
        # Risoluzione nodo ALLINEATA al motore di derivazione (deriva_gusti_ciqual):
        # match ESATTO sul nome, preferendo il nodo 'ing-' e con tiebreak su id, cosi' la
        # pagina legge LO STESSO nodo su cui il motore scrive — fine del "scrivo su un
        # nodo, leggo l'altro" sui doppioni. LIKE resta solo come fallback (ricerca parziale).
        cur.execute("""SELECT name, data FROM nodes
                       WHERE type IN ('Ingrediente','Prodotto') AND LOWER(name)=LOWER(%s)
                       ORDER BY (id LIKE 'ing-%%') DESC, id LIMIT 1""", (nome,))
        row = cur.fetchone()
        if not row:
            cur.execute("""SELECT name, data FROM nodes
                           WHERE type IN ('Ingrediente','Prodotto') AND LOWER(name) LIKE LOWER(%s)
                           ORDER BY LENGTH(name), id LIMIT 1""", (f"%{nome}%",))
            row = cur.fetchone()
        cur.close(); conn.close()
        if not row:
            return jsonify({"trovato": False, "nome_cercato": nome})
        nome_reale, data = row
        dd = data if isinstance(data, dict) else (json.loads(data) if data else {})
        # DECISIONE #44 — aroma dai composti reali: nota concreta prima, carattere
        # caldo/fresco come orientamento secondario. Derivato dal dataset Matter,
        # non dal nodo: None se l'ingrediente non e' nel dataset (nessun inventato).
        aroma = None
        try:
            import aromi
            aroma = aromi.aroma_di(nome_reale) or aromi.aroma_di(nome)
        except Exception:
            aroma = None
        prop = dict(dd.get("proprieta", {}) or {})
        meta = dict(dd.get("proprieta_meta", {}) or {})
        # PICCANTE da principi pungenti documentati (a lettura, niente scrittura DB).
        # Ancora l'asse stimato a un marcatore sorgentato; non tocca un valore verificato
        # al banco. Presenza documentata, non intensita' Scoville.
        try:
            import piccante
            pic = piccante.piccante_di(nome_reale, lang) or piccante.piccante_di(nome, lang)
            if pic:
                vecchio = (meta.get("piccante") or {}).get("stato")
                if vecchio not in ("verificato", "banco", "corretto"):
                    prop["piccante"] = pic["voto"]
                    meta["piccante"] = {
                        "stato": pic["stato"], "fonte": pic["fonte"], "formula": pic["formula"],
                        "stima": True, "nota": pic["nota"], "marcatori": pic["marcatori"],
                    }
        except Exception:
            pass
        # ASTRINGENTE da tannini documentati (stesso metodo, a lettura).
        try:
            import astringente
            ast = astringente.astringente_di(nome_reale, lang) or astringente.astringente_di(nome, lang)
            if ast:
                vecchio = (meta.get("astringente") or {}).get("stato")
                if vecchio not in ("verificato", "banco", "corretto"):
                    prop["astringente"] = ast["voto"]
                    meta["astringente"] = {
                        "stato": ast["stato"], "fonte": ast["fonte"], "formula": ast["formula"],
                        "stima": True, "nota": ast["nota"], "marcatori": ast["marcatori"],
                    }
        except Exception:
            pass
        # AMARO da composti amari documentati, per INGREDIENTE (non volatili: non
        # stanno negli aromi). A lettura, niente scrittura DB. Presenza, non intensita'.
        try:
            import amaro
            am = amaro.amaro_di(nome_reale, lang) or amaro.amaro_di(nome, lang)
            if am:
                vecchio = (meta.get("amaro") or {}).get("stato")
                if vecchio not in ("verificato", "banco", "corretto", "misurato"):
                    prop["amaro"] = am["voto"]
                    meta["amaro"] = {
                        "stato": am["stato"], "fonte": am["fonte"], "formula": am["formula"],
                        "stima": True, "nota": am["nota"], "marcatori": am["marcatori"],
                    }
        except Exception:
            pass
        # TERMICO (direzionale -10..+10) da agonisti recettoriali documentati.
        try:
            import termico
            term = termico.termico_di(nome_reale, lang) or termico.termico_di(nome, lang)
            if term:
                vecchio = (meta.get("termico") or {}).get("stato")
                if vecchio not in ("verificato", "banco", "corretto"):
                    prop["termico"] = term["voto"]
                    meta["termico"] = {
                        "stato": term["stato"], "fonte": term["fonte"], "formula": term["formula"],
                        "stima": True, "nota": term["nota"], "marcatori": term["marcatori"],
                        "direzione": term["direzione"],
                    }
        except Exception:
            pass
        # Note FISSE scritte nel nodo (es. asse acido CIQUAL, da batch): tradotte a
        # lettura per EN/ES. Match esatto sul testo IT; non tocca le note gia'
        # localizzate dai generatori (amaro/astringente/piccante/termico).
        if lang and lang != "it":
            try:
                import i18n_composti as _i18nc
                for _ax, _m in meta.items():
                    if isinstance(_m, dict) and _m.get("nota"):
                        _m["nota"] = _i18nc.nota_fissa(_m["nota"], lang)
            except Exception:
                pass
        return jsonify({
            "trovato": True,
            "nome": nome_reale,
            "proprieta": prop,
            "proprieta_meta": meta,
            "origine": dd.get("origine", ""),
            "kind": dd.get("kind", ""),
            "aroma": aroma,
        })
    except Exception as e:
        try:
            if conn: conn.close()
        except Exception:
            pass
        return jsonify({"errore": str(e)[:150]}), 500


@bp_scheda.route("/v1/aroma/<path:nome>", methods=["GET"])
def aroma_endpoint(nome):
    """Aroma derivato di un ingrediente (decisione #44): note concrete prima,
    carattere caldo/fresco come orientamento secondario. Fonte: dataset Matter.
    {trovato, aroma:{...}} oppure {trovato:False}."""
    try:
        import aromi
        a = aromi.aroma_di(nome)
    except Exception as e:
        return jsonify({"trovato": False, "errore": str(e)[:120]}), 500
    if not a:
        return jsonify({"trovato": False, "nome_cercato": nome})
    return jsonify({"trovato": True, "aroma": a})


@bp_scheda.route("/v1/piccante/<path:nome>", methods=["GET"])
def piccante_endpoint(nome):
    """Principio pungente documentato di un ingrediente (asse piccante ancorato a
    marcatori sorgentati, presenza non intensita'). {trovato, piccante:{...}}."""
    try:
        import piccante
        p = piccante.piccante_di(nome, request.args.get('lang','it'))
    except Exception as e:
        return jsonify({"trovato": False, "errore": str(e)[:120]}), 500
    if not p:
        return jsonify({"trovato": False, "nome_cercato": nome})
    return jsonify({"trovato": True, "piccante": p})


@bp_scheda.route("/v1/astringente/<path:nome>", methods=["GET"])
def astringente_endpoint(nome):
    """Tannino documentato di un ingrediente (asse astringente ancorato a marcatori
    sorgentati, presenza non intensita'). {trovato, astringente:{...}}."""
    try:
        import astringente
        a = astringente.astringente_di(nome, request.args.get('lang','it'))
    except Exception as e:
        return jsonify({"trovato": False, "errore": str(e)[:120]}), 500
    if not a:
        return jsonify({"trovato": False, "nome_cercato": nome})
    return jsonify({"trovato": True, "astringente": a})


@bp_scheda.route("/v1/amaro/<path:nome>", methods=["GET"])
def amaro_endpoint(nome):
    """Composto(i) amaro(i) documentato(i) di un ingrediente (asse amaro ancorato a
    marcatori molecolari per ingrediente, presenza non intensita'). {trovato, amaro:{...}}."""
    try:
        import amaro
        a = amaro.amaro_di(nome, request.args.get('lang','it'))
    except Exception as e:
        return jsonify({"trovato": False, "errore": str(e)[:120]}), 500
    if not a:
        return jsonify({"trovato": False, "nome_cercato": nome})
    return jsonify({"trovato": True, "amaro": a})


@bp_scheda.route("/v1/termico/<path:nome>", methods=["GET"])
def termico_endpoint(nome):
    """Direzione termica di un ingrediente (asse termico -10..+10, ancorato ad agonisti
    recettoriali documentati; direzione, non intensita'). {trovato, termico:{...}}."""
    try:
        import termico
        t = termico.termico_di(nome, request.args.get('lang','it'))
    except Exception as e:
        return jsonify({"trovato": False, "errore": str(e)[:120]}), 500
    if not t:
        return jsonify({"trovato": False, "nome_cercato": nome})
    return jsonify({"trovato": True, "termico": t})


_PAGE = """<!doctype html>
<html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>Scheda · Matter</title>
<link href="https://fonts.googleapis.com/css2?family=Schibsted+Grotesk:wght@600;700;800&family=Hanken+Grotesk:wght@400;500;600;700&display=swap" rel="stylesheet">
<style>
:root{--ink:#1D2A22;--muted:#4A5B50;--ink-soft:#4A5B50;--verde:#1E593C;--seg:#2F8A5F;--segnale:#2F8A5F;
--ocra:#A9802F;--oxblood:#A8504A;--tint:rgba(47,138,95,.10);--riga:rgba(29,42,34,.12);
--disp:'Schibsted Grotesk';--read:'Hanken Grotesk';
--sans:'Hanken Grotesk',ui-sans-serif,system-ui,-apple-system,'Segoe UI',sans-serif;
--r:20px;--r-sm:13px;--r-pill:999px}
*{box-sizing:border-box;margin:0}
body{font-family:var(--read);color:var(--ink);
background:linear-gradient(165deg,#F3F5EF 0%,#E4EDE3 60%,#D3E1D5 100%);min-height:100vh;
padding:18px 16px 48px;overflow-x:hidden}
.wrap{max-width:620px;margin:0 auto}
/* barra in alto: wordmark + occhiello; lo switcher lingua si monta qui da solo */
.topbar-in{display:flex;align-items:center;gap:12px;margin-bottom:14px}
.wm{display:inline-flex;align-items:baseline;gap:5px;font-family:var(--disp);font-weight:700;
font-size:18px;letter-spacing:-.01em;color:var(--ink)}
.wm .bench{background:var(--verde);color:#fff;padding:2px 8px;border-radius:0;font-weight:700}
.eyebrow{font-size:11px;letter-spacing:.14em;text-transform:uppercase;color:var(--ink-soft);font-weight:600}
.top{display:flex;align-items:baseline;gap:10px;margin-bottom:4px}
.kick{font-family:var(--disp);font-weight:700;font-size:12px;color:var(--seg);letter-spacing:.04em;text-transform:uppercase}
h1{font-family:var(--disp);font-weight:800;font-size:30px;letter-spacing:-.02em;line-height:1.05;margin:6px 0 2px;text-transform:capitalize}
.sub{color:var(--muted);font-size:13px;margin-bottom:18px}
.card{background:rgba(255,255,255,.55);border:1px solid rgba(29,42,34,.08);border-radius:var(--r);padding:18px 18px 10px}
.row{display:grid;grid-template-columns:96px 1fr 70px;align-items:center;gap:10px;padding:8px 0;border-bottom:1px solid rgba(29,42,34,.07)}
.row:last-child{border-bottom:none}
.lab{font-family:var(--disp);font-weight:600;font-size:13px;text-transform:capitalize}
.track{height:9px;border-radius:999px;background:rgba(29,42,34,.08);position:relative;overflow:hidden}
.fill{position:absolute;left:0;top:0;bottom:0;border-radius:999px}
.fill.derivato{background:var(--seg)}
.fill.generico{background:var(--seg);opacity:.62}
.fill.marcatori{background:var(--ocra);opacity:.75}
.fill.stimato{background:var(--ocra);opacity:.5}
.val{text-align:right;font-variant-numeric:tabular-nums;font-weight:700;font-size:14px}
.badge{display:inline-block;font-family:var(--disp);font-weight:700;font-size:9.5px;letter-spacing:.03em;
text-transform:uppercase;padding:2px 7px;border-radius:6px;margin-left:7px;vertical-align:1px}
.b-der{background:rgba(47,138,95,.16);color:var(--verde)}
.b-gen{background:rgba(47,138,95,.10);color:#2f7a55}
.b-marc{background:rgba(169,128,47,.22);color:#8a6a28}
.b-sti{background:rgba(169,128,47,.16);color:#8a6a28}
/* riga sobria dei non mappati: l'onestà resta (si dice cosa non c'è), ma non è più un muro grigio */
.nonmap{margin:12px 2px 0;font-size:12px;color:var(--muted);line-height:1.5}
.nonmap b{font-weight:600;color:var(--ink-soft);text-transform:capitalize}
.legend{display:flex;gap:16px;flex-wrap:wrap;margin:16px 2px 0;font-size:12px;color:var(--muted)}
.legend span{display:inline-flex;align-items:center;gap:6px}
.dot{width:10px;height:10px;border-radius:3px;display:inline-block;flex:0 0 auto}
.nota{font-size:11.5px;color:var(--muted);margin-top:14px;line-height:1.5}
.src{font-size:10.5px;color:var(--muted)}
.ph{color:var(--muted);text-align:center;padding:30px 0}
.foto-box{margin:2px 0 16px}
.foto-box img{display:block;width:100%;max-height:220px;object-fit:cover;border-radius:var(--r);border:1px solid rgba(29,42,34,.08)}
.foto-cred{font-size:10.5px;color:var(--muted);margin-top:5px}
.foto-cred a{color:inherit;text-decoration:underline}
.search{display:flex;gap:8px;margin-bottom:18px}
.search input{flex:1;min-width:0;font-family:var(--read);font-size:16px;padding:10px 13px;border-radius:var(--r-sm);
border:1px solid rgba(29,42,34,.15);background:rgba(255,255,255,.7)}
.search button{font-family:var(--disp);font-weight:700;font-size:13px;color:#fff;background:var(--verde);
border:none;border-radius:var(--r-sm);padding:0 16px;cursor:pointer}
</style></head>
<body><div class="wrap">
<div class="topbar-in">
  <span class="wm">Matter<span class="bench">Bench</span></span>
  <span class="eyebrow" data-i18n="kick_top">scheda</span>
</div>
<div class="search">
  <input id="q" data-i18n-ph="cerca_ph" placeholder="cerca un ingrediente (es. parmigiano)" />
  <button onclick="vai()" data-i18n="cerca_btn">Cerca</button>
</div>
<div id="out"><div class="ph" data-i18n="ph_iniziale">Scrivi un ingrediente e premi Cerca.</div></div>
</div>

<!-- i18n (it · en · es) — dizionario di pagina + motore condiviso (prima dell'IIFE: serve _L) -->
<script>
window.I18N_TITLE = {it:"Scheda · Matter", en:"Profile · Matter", es:"Ficha · Matter"};
window.I18N_DICT = {
  kick_top:   {it:"scheda", en:"profile", es:"ficha"},
  cerca_ph:   {it:"cerca un ingrediente (es. parmigiano)", en:"search an ingredient (e.g. parmesan)", es:"busca un ingrediente (p. ej. parmesano)"},
  cerca_btn:  {it:"Cerca", en:"Search", es:"Buscar"},
  ph_iniziale:{it:"Scrivi un ingrediente e premi Cerca.", en:"Type an ingredient and press Search.", es:"Escribe un ingrediente y pulsa Buscar."}
};
</script>
<script src="/static/i18n-nuovo.js"></script>

<script>
var ASSI=["dolce","salato","acido","amaro","umami","grasso","corposita","croccante","astringente","piccante","termico","aroma_fresco","aroma_caldo","effervescenza","fermentato","alcolico"];
/* nomi degli assi tradotti (gli ingredienti NO). Chiave = asse del backend. */
var ASSI_ETI={
  dolce:{it:"dolce",en:"sweet",es:"dulce"},
  salato:{it:"salato",en:"salty",es:"salado"},
  acido:{it:"acido",en:"sour",es:"ácido"},
  amaro:{it:"amaro",en:"bitter",es:"amargo"},
  umami:{it:"umami",en:"umami",es:"umami"},
  grasso:{it:"grasso",en:"fat",es:"graso"},
  corposita:{it:"corposità",en:"body",es:"cuerpo"},
  croccante:{it:"croccante",en:"crunchy",es:"crujiente"},
  astringente:{it:"astringente",en:"astringent",es:"astringente"},
  piccante:{it:"piccante",en:"spicy",es:"picante"},
  termico:{it:"termico",en:"thermal",es:"térmico"},
  aroma_fresco:{it:"aroma fresco",en:"fresh aroma",es:"aroma fresco"},
  aroma_caldo:{it:"aroma caldo",en:"warm aroma",es:"aroma cálido"},
  effervescenza:{it:"effervescenza",en:"effervescence",es:"efervescencia"},
  fermentato:{it:"fermentato",en:"fermented",es:"fermentado"},
  alcolico:{it:"alcolico",en:"alcoholic",es:"alcohólico"}
};
function eti(a){ return (window._L && ASSI_ETI[a]) ? _L(ASSI_ETI[a]) : a; }
var _ultima=null; // ultima risposta, per ri-render al cambio lingua senza refetch
function vai(){var v=document.getElementById('q').value.trim();if(v)location.hash=encodeURIComponent(v);}
document.getElementById('q').addEventListener('keydown',function(e){if(e.key==='Enter')vai();});
function pct(asse,val){ if(asse==='termico'){return ((val+10)/20*100);} return (val/10*100); }
function render(d){
  _ultima=d;
  var out=document.getElementById('out');
  if(!d.trovato){
    out.innerHTML='<div class="ph">'+_L({it:'Nessun ingrediente trovato per ',en:'No ingredient found for ',es:'Ningún ingrediente encontrado para '})+'"'+esc(d.nome_cercato||'')+'".</div>';
    return;
  }
  var prop=d.proprieta||{}, meta=d.proprieta_meta||{};
  // DATA-FIRST: prima gli assi CON un dato (in ordine canonico), poi i non mappati compressi in una riga.
  var mappati=[], nonMap=[];
  ASSI.forEach(function(a){
    if(!(a in prop) || prop[a]===null){ nonMap.push(a); } else { mappati.push(a); }
  });
  var righe=mappati.map(function(a){
    var lab=eti(a);
    var v=prop[a]; var st=(meta[a]&&meta[a].stato)||'stimato';
    var isGen=(st==='derivato-da-generico'); var isDer=(st==='derivato'); var isMarc=(st==='presenza-marcatori');
    var cls=isDer?'derivato':(isGen?'generico':(isMarc?'marcatori':'stimato'));
    var badge=isDer
      ?'<span class="badge b-der">'+_L({it:'derivato',en:'derived',es:'derivado'})+'</span>'
      :isGen
      ?'<span class="badge b-gen">'+_L({it:'da generico',en:'from generic',es:'de genérico'})+'</span>'
      :isMarc
      ?'<span class="badge b-marc">'+_L({it:'marcatori amari',en:'bitter markers',es:'marcadores amargos'})+'</span>'
      :'<span class="badge b-sti">'+_L({it:'stimato',en:'estimated',es:'estimado'})+'</span>';
    var extraUm=(a==='umami'&&(isDer||isGen))?(' \\u00b7 '+_L({it:'glutammato libero, non EUC',en:'free glutamate, not EUC',es:'glutamato libre, no EUC'})):'';
    var gz=meta[a]&&meta[a].grezzo;
    if(gz&&typeof gz==='object')gz=gz.glutammato_mg; // il motore umami EUC salva grezzo come dict: mostra il glutammato libero
    var src=(meta[a]&&meta[a].fonte)?('<div class="src">'+esc(meta[a].fonte)+(gz!=null?(' \\u00b7 '+esc(String(gz))):'')+extraUm+'</div>'):'';
    return '<div class="row"><div class="lab">'+lab+badge+'</div>'+
      '<div><div class="track"><div class="fill '+cls+'" style="width:'+Math.max(0,Math.min(100,pct(a,v)))+'%"></div></div>'+src+'</div>'+
      '<div class="val">'+v+'</div></div>';
  }).join('');
  var corpoCard;
  if(mappati.length){
    corpoCard='<div class="card">'+righe+'</div>';
  }else{
    corpoCard='<div class="card"><div class="ph">'+_L({it:'Nessun asse del gusto mappato per questo ingrediente.',en:'No taste axis mapped for this ingredient.',es:'Ningún eje del sabor mapeado para este ingrediente.'})+'</div></div>';
  }
  var nonMapHtml='';
  if(nonMap.length){
    var nomi=nonMap.map(function(a){return '<b>'+esc(eti(a))+'</b>';}).join(', ');
    nonMapHtml='<div class="nonmap">'+_L({it:'Non mappati: ',en:'Not mapped: ',es:'No mapeados: '})+nomi+'.</div>';
  }
  var sub=(d.origine?(_L({it:'origine: ',en:'origin: ',es:'origen: '})+esc(d.origine)+' \\u00b7 '):'')+
    _L({it:'scala 0–10 \\u00b7 termico da −10 a +10',en:'scale 0–10 \\u00b7 thermal from −10 to +10',es:'escala 0–10 \\u00b7 térmico de −10 a +10'});
  out.innerHTML='<div class="top"><span class="kick">'+_L({it:'Profilo del gusto',en:'Taste profile',es:'Perfil de sabor'})+'</span></div>'+
    '<h1>'+esc(d.nome)+'</h1>'+
    '<div class="sub">'+sub+'</div>'+
    '<div class="foto-box" id="foto-box"></div>'+
    corpoCard+nonMapHtml+
    '<div class="legend"><span><i class="dot" style="background:#2F8A5F"></i>'+_L({it:'derivato (da misura compositiva, fonte citata per asse)',en:'derived (from compositional measurement, source cited per axis)',es:'derivado (de medida composicional, fuente citada por eje)'})+'</span>'+
    '<span><i class="dot" style="background:#2F8A5F;opacity:.62"></i>'+_L({it:'da generico (ereditato dalla specie, non misurato su questa varietà)',en:'from generic (inherited from the species, not measured on this variety)',es:'de genérico (heredado de la especie, no medido en esta variedad)'})+'</span>'+
    '<span><i class="dot" style="background:#A9802F;opacity:.75"></i>'+_L({it:'marcatori amari (presenza di composti amari noti, non intensità misurata)',en:'bitter markers (presence of known bitter compounds, not measured intensity)',es:'marcadores amargos (presencia de compuestos amargos conocidos, no intensidad medida)'})+'</span>'+
    '<span><i class="dot" style="background:#A9802F;opacity:.5"></i>'+_L({it:'stimato (modello AI)',en:'estimated (AI model)',es:'estimado (modelo IA)'})+'</span>'+
    '<span><i class="dot" style="background:rgba(29,42,34,.12)"></i>'+_L({it:'non mappato',en:'not mapped',es:'no mapeado'})+'</span></div>'+
    '<div class="nota">'+_L({
      it:'I valori <b>derivati</b> sono calcolati da una formula dichiarata sulla composizione misurata; la fonte è citata su ogni asse. Non sono una misura sensoriale diretta: sono un indice compositivo, correggibile al banco. I valori <b>stimati</b> sono una valutazione del modello. Dove non c\\u2019è dato, si dichiara — non si inventa uno zero.',
      en:'<b>Derived</b> values are computed from a declared formula on the measured composition; the source is cited on each axis. They are not a direct sensory measurement: they are a compositional index, correctable at the bench. <b>Estimated</b> values are a model judgement. Where there is no data, it is declared — no zero is invented.',
      es:'Los valores <b>derivados</b> se calculan con una fórmula declarada sobre la composición medida; la fuente se cita en cada eje. No son una medida sensorial directa: son un índice composicional, corregible en la mesa de trabajo. Los valores <b>estimados</b> son una valoración del modelo. Donde no hay dato, se declara — no se inventa un cero.'
    })+'</div>';
  caricaFoto(d.nome);
}
function esc(s){return String(s).replace(/[&<>"']/g,function(c){return {'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c];});}
// FOTO editoriale: SUPPORTO, non sostituisce nome/provenienza. Esce solo se trovata davvero,
// col credito sempre visibile. Se url null -> nessun box foto (niente placeholder finto).
// PR-I2 (C6): solo foto dal nostro server (/img/c/...). Credito come chiedono Pexels/Pixabay:
// fotografo con link alla pagina della foto + link alla fonte (solo link, nessun caricamento).
function lnk(t,h){return '<a href="'+esc(h)+'" target="_blank" rel="noopener noreferrer">'+esc(t)+'</a>';}
function caricaFoto(nome){
  var box=document.getElementById('foto-box'); if(!box){return;}
  fetch('/v1/foto-ingrediente-nuovo/'+encodeURIComponent(nome)).then(function(r){return r.json();})
    .then(function(f){
      if(f&&f.url&&String(f.url).indexOf('/img/c/')===0){
        var cr='';
        if(f.fonte&&f.fonte_home){
          var chi=f.autore?((f.fonte_url?lnk(f.autore,f.fonte_url):esc(f.autore))+_L({it:' su ',en:' on ',es:' en '})):'';
          cr='<div class="foto-cred">'+_L({it:'Foto: ',en:'Photo: ',es:'Foto: '})+chi+lnk(f.fonte,f.fonte_home)+'</div>';
        }else if(f.credito){cr='<div class="foto-cred">'+esc(f.credito)+'</div>';}
        box.innerHTML='<img src="'+esc(f.url)+'" alt="'+esc(nome)+'" loading="lazy" onerror="this.parentNode.hidden=true">'+cr;
      }
    }).catch(function(){});
}
function carica(){
  var h=decodeURIComponent((location.hash||'').replace(/^#/,''));
  if(!h){var m=location.pathname.match(/\\/scheda-gusto\\/(.+)$/);if(m&&m[1]){h=decodeURIComponent(m[1]);}}
  if(!h){return;}
  document.getElementById('q').value=h;
  document.getElementById('out').innerHTML='<div class="ph">'+((window._L)?_L({it:'Carico…',en:'Loading…',es:'Cargando…'}):'…')+'</div>';
  fetch('/v1/profilo-gusto/'+encodeURIComponent(h)).then(function(r){return r.json();})
    .then(render).catch(function(){document.getElementById('out').innerHTML='<div class="ph">'+_L({it:'Errore di rete.',en:'Network error.',es:'Error de red.'})+'</div>';});
}
// al cambio lingua: ri-rende l'ultima scheda (senza refetch) così assi/legenda/nota si traducono
window.onI18nApply=function(){ if(_ultima) render(_ultima); };
window.addEventListener('hashchange',carica); carica();
</script>
</body></html>"""


@bp_scheda.route("/scheda-gusto/", defaults={"nome": ""})
@bp_scheda.route("/scheda-gusto/<path:nome>")
def scheda_gusto_page(nome):
    # Pagina orfana dopo PR #266 (Componi ricollegato al lab): la vecchia scheda
    # con skin propria e zero navigazione di ritorno era una trappola. Il perno
    # ora e' il dettaglio-ingrediente /lab/<nome>. Reindirizziamo la', senza
    # toccare l'endpoint dati /v1/profilo-gusto/<nome>, ancora usato da Componi.
    nome = (nome or "").strip()
    if not nome:
        return redirect("/nuovo", code=302)
    return redirect("/lab/" + nome, code=302)
