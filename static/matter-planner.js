// ═══ MATTER-PLANNER.js — Planner Menu (5ª porta: PROGETTARE) ═══
(function(){
var _pl = { giorni:30, slot:['primo','secondo','contorno'], no_ripeti:5, mese:(new Date().getMonth()+1), budget:null, escludi:[], lock:{}, step:1, risposta:null };
var _PORTATE = ['antipasto','primo','secondo','contorno','dolce','pane','drink'];
var _MESI = ['','Gennaio','Febbraio','Marzo','Aprile','Maggio','Giugno','Luglio','Agosto','Settembre','Ottobre','Novembre','Dicembre'];

window._plSetGiorni=function(n){ _pl.giorni=n; _plReRender(); };
window._plStep=function(n){ _pl.step=n; _plReRender(); };
// mese e cursore: funzioni GLOBALI (collaudo 22/12, P-1). Prima gli attributi onchange/oninput
// scrivevano in «_pl», che è chiuso dentro questo modulo: errore JS, e al server arrivavano
// il mese corrente e 5 giorni qualunque cosa si scegliesse.
window._plSetMese=function(v){ var n=parseInt(v,10); if(n>=1 && n<=12) _pl.mese=n; };
window._plSetRipeti=function(v){
  var n=parseInt(v,10); if(!(n>=1)) return; _pl.no_ripeti=Math.min(n,14);
  var el=document.getElementById('pl-ripeti-v'); if(el) el.textContent=_pl.no_ripeti+' giorni';
};
function _plEuro(x){ return '€'+Number(x).toFixed(2).replace('.',','); }
// testo per la chat (collaudo 22/12, P-4): il menu generato, in parole, entro i 1200 caratteri del ponte.
function _plTestoChat(d){
  var MAX=1150, a=d.analisi||{}, mc=d.meta_config||{};
  var testa='Ho progettato con il Planner un menu di '+_pl.giorni+' giorni, mese di partenza '+_MESI[_pl.mese]+', '
    + _pl.slot.length+' portate al giorno ('+_pl.slot.join(', ')+'), senza ripetere un piatto per '+_pl.no_ripeti+' giorni.';
  if(_pl.escludi.length) testa+=' Esclusi: '+_pl.escludi.join(', ')+'.';
  if(a.food_cost_medio_giorno_eur!=null){
    var parz=(a.food_cost_piatti_parziali||0)+(a.food_cost_piatti_senza_prezzo||0);
    testa+=' Food cost medio stimato: '+_plEuro(a.food_cost_medio_giorno_eur)+' al giorno'+(parz?' (parziale: '+parz+' piatti senza tutti i prezzi)':'')+'.';
  }
  var coda=' Come lo miglioro per varietà, stagionalità e food cost?';
  var gruppi={}, ordine=[];
  (d.calendario||[]).forEach(function(g){ (g.slot_piatti||[]).forEach(function(sp){
    if(!sp.nome) return;
    var p=sp.portata||'altro';
    if(!gruppi[p]){ gruppi[p]=[]; ordine.push(p); }
    if(gruppi[p].indexOf(sp.nome)<0) gruppi[p].push(sp.nome);
  }); });
  var spazio=MAX-testa.length-coda.length, quota=ordine.length?Math.floor(spazio/ordine.length):0, corpo='';
  ordine.forEach(function(p){
    var lista=gruppi[p], pezzo=' '+p.charAt(0).toUpperCase()+p.slice(1)+': ', messi=0;
    for(var i=0;i<lista.length;i++){
      var prova=pezzo+(messi?'; ':'')+lista[i];
      if(prova.length+12>quota) break;
      pezzo=prova; messi++;
    }
    if(!messi) return;
    if(messi<lista.length) pezzo+=' (e altri '+(lista.length-messi)+')';
    corpo+=pezzo+'.';
  });
  return (testa+corpo+coda).slice(0,1200);
}
window._plTestoChat=function(d){ return _plTestoChat(d||_pl.risposta||{}); };
window._plOttimizza=function(){
  var d=_pl.risposta; if(!d || d.errore) return;
  var testo=_plTestoChat(d);
  // il testo resta nel campo della chat, modificabile: parte solo quando l'utente preme Chiedi
  if(typeof window._chatConContesto==='function'){ window._chatConContesto('planner', { nome:'il tuo menu di '+(_pl.giorni||30)+' giorni', planner_id:d.planner_id||'', testo:testo }); }
};
window.apriPlanner = function(){ _pl.step=1; _pl.risposta=null; _apriVista('Planner Menu', _plRender()); };

function _plRender(){
  if(_pl.step===1) return _plStep1();
  if(_pl.step===2) return _plStep2();
  if(_pl.step===3) return _plStep3();
  return _plStep4();
}
function _plReRender(){ var b=document.getElementById('vista-body'); if(b){ b.innerHTML=_plRender(); b.scrollTop=0; } }
window._plReRender=_plReRender;

// ── SCHERMATA 1: OBIETTIVO ──
function _plStep1(){
  var e=_escV;
  var slotChips=_PORTATE.map(function(p){
    var on=_pl.slot.indexOf(p)>=0;
    return '<button class="pl-portata'+(on?' sel':'')+'" onclick="_plToggleSlot(\''+p+'\')">'+e(p)+'</button>';
  }).join('');
  return '<div class="pl-head"><span class="pl-num">1/4</span><span class="pl-eyebrow">— L\'OBIETTIVO</span></div>'
    + '<div class="pl-h">Cosa vuoi<br>progettare?</div>'
    + '<div class="pl-lab">PERIODO</div>'
    + '<div class="pl-btn-row">'
    +   '<button class="pl-btn'+(_pl.giorni===30?' sel':'')+'" onclick="_plSetGiorni(30)">30 giorni</button>'
    +   '<button class="pl-btn'+(_pl.giorni===60?' sel':'')+'" onclick="_plSetGiorni(60)">60 giorni</button>'
    + '</div>'
    + '<div class="pl-lab">PORTATE PER GIORNO <span class="pl-lab-sub">('+_pl.slot.length+' selezionate)</span></div>'
    + '<div class="pl-portate-grid">'+slotChips+'</div>'
    + '<div class="pl-lab">MESE DI PARTENZA (stagionalità)</div>'
    + '<select class="pl-select" id="pl-mese" aria-label="Mese di partenza (stagionalità)" onchange="_plSetMese(this.value)">'+_MESI.map(function(m,i){ return i?'<option value="'+i+'"'+(i===_pl.mese?' selected':'')+'>'+m+'</option>':''; }).join('')+'</select>'
    + '<button class="pl-avanti" onclick="_plVai2()">Avanti · Regole →</button>';
}
window._plToggleSlot=function(p){ var i=_pl.slot.indexOf(p); if(i>=0){ if(_pl.slot.length>1) _pl.slot.splice(i,1); } else _pl.slot.push(p); _plReRender(); };
window._plVai2=function(){ _pl.step=2; _plReRender(); };

// ── SCHERMATA 2: REGOLE ──
function _plStep2(){
  return '<div class="pl-head"><span class="pl-num">2/4</span><span class="pl-eyebrow">— LE REGOLE</span></div>'
    + '<div class="pl-h">Con quali<br>vincoli?</div>'
    + '<div class="pl-lab">NON RIPETERE UN PIATTO PER <span class="pl-lab-sub" id="pl-ripeti-v">'+_pl.no_ripeti+' giorni</span></div>'
    + '<input type="range" class="pl-range" min="1" max="14" value="'+_pl.no_ripeti+'" oninput="_plSetRipeti(this.value)" onchange="_plSetRipeti(this.value)">'
    + '<div class="pl-lab">FOOD COST TARGET €/GIORNO (opzionale)</div>'
    + '<div class="pl-inp-u"><input type="number" inputmode="decimal" id="pl-budget" placeholder="es. 6" value="'+(_pl.budget!=null?_pl.budget:'')+'"><span>€</span></div>'
    + '<div class="pl-lab">INGREDIENTI DA ESCLUDERE (opzionale)</div>'
    + '<input class="pl-inp" id="pl-escludi" placeholder="'+_t('ph_escludi')+'" value="'+_escV(_pl.escludi.join(', '))+'">'
    + '<button class="pl-progetta" onclick="_plGenera()">Progetta il menu →</button>';
}
window._plGenera=function(){
  // i campi esistono solo al passo 2: da «↻ Rigenera» (passo 3) restano budget ed esclusioni di prima
  // (prima venivano azzerati: il menu rigenerato perdeva l'esclusione degli allergeni)
  var bv=document.getElementById('pl-budget'); if(bv) _pl.budget = bv.value?parseFloat(bv.value):null;
  var ev=document.getElementById('pl-escludi'); if(ev) _pl.escludi = ev.value?ev.value.split(',').map(function(x){return x.trim();}).filter(Boolean):[];
  _pl.step=3;
  var b=document.getElementById('vista-body');
  if(b) b.innerHTML='<div class="pl-head pl-head3"><span class="pl-eyebrow">◎ IL CALENDARIO</span></div><div class="skel-card skeleton" style="height:300px;margin:16px"></div>';
  var body={ giorni:_pl.giorni, slot:_pl.slot, no_ripeti_giorni:_pl.no_ripeti, mese:_pl.mese };
  if(_pl.budget!=null) body.target_food_cost_giorno=_pl.budget;
  if(_pl.escludi.length) body.escludi_ingredienti=_pl.escludi;
  if(Object.keys(_pl.lock).length) body.lock=_pl.lock;
  fetch('/v1/planner/genera',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})
    .then(function(r){return r.json();})
    .then(function(j){ _pl.risposta=j; _plReRender(); })
    .catch(function(){ _pl.risposta={errore:true}; _plReRender(); });
};

// ── SCHERMATA 3: CALENDARIO ──
function _plStep3(){
  var e=_escV, d=_pl.risposta;
  if(!d || d.errore) return '<div class="pl-head pl-head3"><span class="pl-eyebrow">◎ IL CALENDARIO</span></div><div class="vista-empty">Errore nella generazione. <button class="pl-btn" onclick="_plStep(2)">Torna alle regole</button></div>';
  var cal=d.calendario||[];
  var ea=(d.meta_config||{}).esclusione_allergeni||{}, rigaAll='';
  if(ea.allergeni && ea.allergeni.length){
    var nEs=ea.piatti_esclusi||0;
    rigaAll='<div class="pl-cal-allergeni" role="status">Allergeni esclusi ('+e(ea.allergeni.map(function(x){return x.nome.toLowerCase();}).join(', '))+'): '
      + (nEs===1?'1 piatto tolto':nEs+' piatti tolti')+(ea.di_cui_nel_dubbio?', di cui '+ea.di_cui_nel_dubbio+' nel dubbio':'')
      + '. Controlla sempre le etichette.</div>';
  }
  var giorni=cal.map(function(g){
    // food cost REALE: null = nessun prezzo disponibile (dichiarato, non riempito); * = parziale
    var fcGiornoTxt=(g.food_cost_giorno!=null? '€'+g.food_cost_giorno+(g.food_cost_giorno_parziale?'*':'') : 'n.d.');
    var piatti=(g.slot_piatti||[]).map(function(sp){
      var fcP=(sp.food_cost_teorico!=null? '€'+sp.food_cost_teorico+(sp.food_cost_parziale?'*':'') : 'n.d.');
      return '<div class="pl-piatto"><span class="pl-piatto-portata">'+e(sp.portata)+'</span><span class="pl-piatto-nome">'+e(sp.nome)+'</span><span class="pl-piatto-fc">'+fcP+'</span></div>';
    }).join('');
    return '<div class="pl-giorno'+(g.sfora_budget?' sfora':'')+'">'
      + '<div class="pl-giorno-top"><span class="pl-giorno-n">Giorno '+g.giorno_index+'</span><span class="pl-giorno-fc'+(g.sfora_budget?' sfora':'')+'">'+fcGiornoTxt+'</span></div>'
      + piatti + '</div>';
  }).join('');
  return '<div class="pl-head pl-head3"><span class="pl-eyebrow">◎ IL CALENDARIO</span><span class="pl-ricetta-lab">'+_pl.giorni+' GIORNI</span></div>'
    + '<div class="pl-cal-sommario">'+_pl.slot.length+' portate/giorno · '+(_pl.budget!=null?'target €'+_pl.budget:'nessun budget')+'</div>'
    + rigaAll
    + '<div class="pl-cal">'+giorni+'</div>'
    + '<div class="pl-cal-nota" style="font-size:11.5px;opacity:.7;margin:6px 2px 12px;line-height:1.5">Food cost reale dagli ingredienti · <b>*</b> = parziale (alcuni ingredienti senza prezzo) · <b>n.d.</b> = prezzi non disponibili. Prezzi: il tuo listino quando c&#39;è, altrimenti nodi del grafo + ISMEA 2024-2025 (orientativi). Vedi l&#39;analisi per la fonte.</div>'
    + '<button class="pl-genera-btn" onclick="_plGenera()">↻ Rigenera</button>'
    + '<button class="pl-analisi-btn" onclick="_plStep(4)">Vedi l\'analisi →</button>'
    + '<button class="pl-ottimizza-btn" onclick="_plOttimizza()">◎ Ottimizza con Matter</button>';
}

// ── SCHERMATA 4: ANALISI ──
function _plStep4(){
  var e=_escV, d=_pl.risposta||{}, a=d.analisi||{};
  var righe=[
    ['Piatti totali', a.n_piatti_totali!=null?a.n_piatti_totali:'—', false],
    ['Piatti unici (varietà)', a.piatti_unici!=null?a.piatti_unici:'—', false],
    ['Food cost medio/giorno', a.food_cost_medio_giorno_eur!=null?'€'+a.food_cost_medio_giorno_eur:'n.d.', true],
    ['Food cost totale periodo', a.food_cost_totale_periodo_eur!=null?'€'+a.food_cost_totale_periodo_eur:'n.d.', true],
    ['Piatti con food cost', (a.food_cost_piatti_con_prezzo!=null? a.food_cost_piatti_con_prezzo+' su '+a.n_piatti_totali : '—'), false],
    ['Food cost parziale', (a.food_cost_piatti_parziali!=null? a.food_cost_piatti_parziali+' piatti' : '—'), false]
  ];
  var fcFonte = a.food_cost_fonte || '';
  var varieta = (a.piatti_unici && a.n_piatti_totali) ? Math.round(a.piatti_unici/a.n_piatti_totali*100) : null;
  return '<div class="pl-head pl-head3"><span class="pl-eyebrow">◎ L\'ANALISI</span></div>'
    + '<div class="pl-h">Il tuo menu<br>in numeri.</div>'
    + (varieta!=null?'<div class="pl-varieta"><div class="pl-varieta-n">'+varieta+'%</div><div class="pl-varieta-lab">varietà del menu — quanti piatti diversi sul totale</div></div>':'')
    + '<div class="pl-analisi-box">'+righe.map(function(r){ return '<div class="pl-an-row"><span class="pl-an-k">'+e(r[0])+'</span><span class="pl-an-v'+(r[2]?' evid':'')+'">'+e(String(r[1]))+'</span></div>'; }).join('')+'</div>'
    + (fcFonte?'<div class="pl-an-fonte" style="font-size:11.5px;opacity:.7;margin:8px 2px 0;line-height:1.5">Fonte food cost: '+e(fcFonte)+'.</div>':'')
    + '<button class="pl-genera-btn" onclick="_plStep(3)">← Torna al calendario</button>';
}
})();
