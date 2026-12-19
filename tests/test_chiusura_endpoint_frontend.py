"""Frontend delle rotte chiuse in questa PR: con un 429/403/404 NUOVO la pagina deve mostrare un
messaggio chiaro, non una scheda vuota o un «non ho trovato niente» che invita a riprovare.
Funzioni VERE estratte dai file (static/*.js, templates/*.html), eseguite con node e un fetch
finto (tests/js_funzioni.py). Nessuna rete, nessun browser."""
from js_funzioni import esegui, estrai_funzione, leggi

MSG = "Troppe richieste in poco tempo. Aspetta un minuto e riprova."
R429 = {"status": 429, "corpo": {"errore": "troppe_richieste", "messaggio": MSG}}

# aspetta che le catene .then() senza await finiscano
TICK = "for (let i = 0; i < 20; i++) await new Promise(function(r){ setImmediate(r); });"
STUB = """
function _escV(s){ return String(s); }
function esc(s){ return String(s); }
function _statoHeaders(h){ return h || {}; }
function _toast(){}
function _t(k){ return k; }
"""


def test_filosofia_429_mostra_il_messaggio():
    f = estrai_funzione(leggi("static/matter.js"), "async function _generaFilosofia(")
    corpo = """
    document.getElementById('cf-vibe').value = 'trattoria';
    await _generaFilosofia();
    esito({out: document.getElementById('cf-out').innerHTML, filosofia: _cartaFilosofia});
    """
    e = esegui(STUB + "var _cartaFilosofia = null;\n" + f, corpo, R429)
    assert MSG in e["out"]
    assert e["filosofia"] is None          # nessuna filosofia vuota salvata


def test_filosofia_200_invariata():
    f = estrai_funzione(leggi("static/matter.js"), "async function _generaFilosofia(")
    corpo = """
    document.getElementById('cf-vibe').value = 'trattoria';
    await _generaFilosofia();
    esito({out: document.getElementById('cf-out').innerHTML});
    """
    e = esegui(STUB + "var _cartaFilosofia = null;\n" + f, corpo,
               {"status": 200, "corpo": {"ok": True, "filosofia_riassunto": "Acidità alta"}})
    assert "Acidità alta" in e["out"]


def test_galileo_429_mostra_il_messaggio_e_resta_attivo():
    f = estrai_funzione(leggi("static/matter.js"), "window._galInvia=function(")
    prep = STUB + """
    var _galBusy = false;
    var _ultimo = null;
    function _formattaRispostaChat(s){ return s; }
    function _galAutonomia(){}
    document.createElement = function(){ var x = _nuovo('nuovo'); x.scrollIntoView = function(){};
      x.insertAdjacentHTML = function(){}; _ultimo = x; return x; };
    var _fl = document.getElementById('gal-flusso');
    _fl.querySelector = function(){ return null; }; _fl.insertAdjacentHTML = function(){};
    var window = {};
    """
    corpo = """
    document.getElementById('gal-input').value = 'ciao';
    window._galInvia();
    """ + TICK + """
    esito({risp: _ultimo.innerHTML, busy: _galBusy,
           input_spento: document.querySelector('.gal-bar input').disabled});
    """
    e = esegui(prep + f, corpo, R429)
    assert MSG in e["risp"]
    assert e["busy"] is False
    assert e["input_spento"] is False      # non è «energia esaurita»: si può riprovare


def test_diagnosi_app_429_mostra_il_messaggio():
    f = estrai_funzione(leggi("static/matter-diagnosi.js"), "function _diagRender(")
    corpo = """
    _diagRender(%s, 'maionese impazzita');
    esito({box: document.getElementById('diag-esito').innerHTML});
    """ % ('{"errore": "troppe_richieste", "messaggio": "%s"}' % MSG)
    e = esegui(STUB + "var _PROB = {};\n" + f, corpo, R429)
    assert MSG in e["box"]
    assert "Non ho trovato" not in e["box"]


def test_diagnosi_app2_429_mostra_il_messaggio():
    f = estrai_funzione(leggi("templates/index2.html"), "function renderCausa(")
    corpo = """
    renderCausa(%s, 'maionese impazzita');
    esito({box: document.getElementById('ca-esito').innerHTML});
    """ % ('{"errore": "troppe_richieste", "messaggio": "%s"}' % MSG)
    e = esegui(STUB + "var _PROB = {};\n" + f, corpo, R429)
    assert MSG in e["box"]
    assert "Non ho ancora" not in e["box"]


def test_composer_429_mostra_il_messaggio():
    f = estrai_funzione(leggi("static/matter-composer2.js"), "function _cmpRenderTimeline(")
    corpo = """
    _cmpRenderTimeline(%s);
    esito({box: document.getElementById('cmp-timeline').innerHTML});
    """ % ('{"errore": "troppe_richieste", "messaggio": "%s"}' % MSG)
    e = esegui(STUB + "var _co = {da: 60, a: 70};\n" + f, corpo, R429)
    assert MSG in e["box"]
    assert "Nessun effetto" not in e["box"]


def _causa_nuovo(risposta):
    testo = leggi("templates/causa-nuovo.html")
    f = estrai_funzione(testo, 'form.addEventListener("submit", function(e){') + ");"
    prep = STUB + """
    var _stati = [], _mostrati = 0, _ultima = null, inCorso = false;
    function mostraStato(t, err){ _stati.push({t: t, err: !!err}); }
    function pulisciStato(){}
    function mostraRisultati(){ _mostrati++; }
    function devId(){ return 'dev-1'; }
    var form = document.getElementById('form');
    var inpSintomo = document.getElementById('sintomo');
    var selDisc = document.getElementById('disc');
    var btn = document.getElementById('btn');
    var risultati = document.getElementById('risultati');
    """
    corpo = """
    inpSintomo.value = 'maionese impazzita';
    form._ascolti.submit({preventDefault: function(){}});
    """ + TICK + """
    esito({stati: _stati, mostrati: _mostrati, btn_spento: btn.disabled});
    """
    return esegui(prep + f, corpo, risposta)


def test_causa_nuovo_429_mostra_il_messaggio():
    e = _causa_nuovo(R429)
    assert e["stati"][-1] == {"t": MSG, "err": True}
    assert e["mostrati"] == 0
    assert e["btn_spento"] is False


def test_causa_nuovo_200_invariato():
    e = _causa_nuovo({"status": 200, "corpo": {"cause": [{"causa": "c"}]}})
    assert e["mostrati"] == 1


def _menu_nuovo(nome_funzione, chiamata, risposta):
    t = leggi("static/menu-nuovo.js")
    f = estrai_funzione(t, "function strumPost(") + "\n" + estrai_funzione(t, nome_funzione)
    prep = STUB + """
    function $(id){ return document.getElementById(id); }
    function L(o){ return o.it; }
    function devId(){ return 'dev-1'; }
    function strumDisc(){ return 'bar'; }
    function strumAccFetch(){}
    function FormData(){ this.append = function(){}; }
    """
    corpo = chiamata + TICK + """
    esito({naming: document.getElementById('vl-naming-out').textContent,
           foto: document.getElementById('vl-foto-out').textContent,
           desc: document.getElementById('vl-desc').value});
    """
    return esegui(prep + f, corpo, risposta)


def test_menu_nuovo_naming_429_mostra_il_messaggio():
    e = _menu_nuovo("function proponiNome(",
                    "document.getElementById('vl-desc').value = 'fragola, basilico'; proponiNome();", R429)
    assert e["naming"] == MSG


def test_menu_nuovo_foto_429_mostra_il_messaggio():
    e = _menu_nuovo("function riconosciFoto(", "riconosciFoto([{}]);", R429)
    assert e["foto"] == MSG
    assert e["desc"] == ""                 # la descrizione non viene toccata


def test_nodo_404_mostra_la_nota():
    # /nodo con id inesistente risponde 404 {risposta: null, nota}: renderRisp (matter-chat.js,
    # usata da apriNodo) mostra la nota con renderNota. Nessuna modifica al frontend serve.
    # solo l'inizio della funzione (il resto ha template literal annidati): basta il primo ramo
    t = leggi("static/matter-chat.js")
    i = t.index("window.renderRisp = function(")
    fine = "if(!j.risposta){renderNota(domanda,j.nota,j.connessi);return;}"
    f = t[i:t.index(fine, i) + len(fine)] + "}"
    prep = STUB + """
    var window = {}; var _note = [];
    function renderNota(dom, nota){ _note.push(nota); }
    document.getElementById('thinking').remove = function(){};
    """
    corpo = """
    window.renderRisp('Elemento', {errore: 'nodo_non_trovato', risposta: null,
                      nota: 'Questo elemento non è nel grafo di Matter.'}, true);
    esito({note: _note});
    """
    e = esegui(prep + f, corpo, {"status": 404, "corpo": {}})
    assert e["note"] == ["Questo elemento non è nel grafo di Matter."]


def test_quality_test_manda_la_chiave_nell_header_e_spiega_il_403():
    f = estrai_funzione(leggi("static/quality_test.html"), "async function evalChat(")
    prep = """
    var _opz = null;
    fetch = async function(url, opz){ _opz = {url: url, opz: opz};
      return {ok: false, status: 403, json: async function(){ return {errore: 'non autorizzato'}; }}; };
    """
    corpo = """
    document.getElementById('admin-secret').value = 'chiave';
    const v = await evalChat('d', 'r', 'a');
    esito({url: _opz.url, header: _opz.opz.headers['X-Admin-Secret'], voto: v.voto_globale,
           stato: document.getElementById('status').textContent});
    """
    e = esegui(prep + f, corpo, {"status": 403, "corpo": {}})
    assert e["header"] == "chiave"
    assert "?s=" not in e["url"]
    assert e["voto"] == 0
    assert "Chiave admin" in e["stato"]
