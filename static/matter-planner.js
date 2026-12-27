// ═══ MATTER-PLANNER.js — Planner Menu (5ª porta: PROGETTARE) ═══
(function(){
var _pl = { giorni:30, slot:['primo','secondo','contorno'], no_ripeti:5, mese:(new Date().getMonth()+1), budget:null, escludi:[], rigorosa:false, lock:{}, step:1, risposta:null };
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
  var _ea=(d.meta_config||{}).esclusione_allergeni||{};
  if(_ea.non_verificati && !_ea.modalita_rigorosa) testa+=' Alcuni piatti non sono verificati per gli allergeni esclusi.';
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
    + _plInterruttore()
    + '<button class="pl-progetta" onclick="_plGenera()">Progetta il menu →</button>';
}
// Identità del Quaderno per il food cost col TUO listino (PR quaderno-account): il motore usa
// «prezzo tuo > grafo > ISMEA», ma la pagina non mandava nessuna identità, quindi il listino non
// entrava mai. Ora: X-Device-Id (solo se è già un UUID salvato: niente id nuovi qui) e X-Token se
// hai fatto l'accesso (il listino è sull'account). Mai il token come device_id.
function _plIdentita(h){
  h = h || {};
  try{
    var d = localStorage.getItem('matter_device_id');
    if(d && /^[0-9a-fA-F-]{36}$/.test(d)) h['X-Device-Id'] = d;
    var tk = localStorage.getItem('matter_token');
    if(tk) h['X-Token'] = tk;
  }catch(e){}
  return h;
}
window._plGenera=function(){
  // i campi esistono solo al passo 2: da «↻ Rigenera» (passo 3) restano budget ed esclusioni di prima
  // (prima venivano azzerati: il menu rigenerato perdeva l'esclusione degli allergeni)
  var bv=document.getElementById('pl-budget'); if(bv) _pl.budget = bv.value?parseFloat(bv.value):null;
  var ev=document.getElementById('pl-escludi'); if(ev) _pl.escludi = ev.value?ev.value.split(',').map(function(x){return x.trim();}).filter(Boolean):[];
  var rv=document.getElementById('pl-rigorosa'); if(rv) _pl.rigorosa = !!rv.checked;
  _pl.step=3;
  var b=document.getElementById('vista-body');
  if(b) b.innerHTML='<div class="pl-head pl-head3"><span class="pl-eyebrow">◎ IL CALENDARIO</span></div><div class="skel-card skeleton" style="height:300px;margin:16px"></div>';
  var body={ giorni:_pl.giorni, slot:_pl.slot, no_ripeti_giorni:_pl.no_ripeti, mese:_pl.mese };
  if(_pl.budget!=null) body.target_food_cost_giorno=_pl.budget;
  if(_pl.escludi.length) body.escludi_ingredienti=_pl.escludi;
  body.modalita_rigorosa=!!_pl.rigorosa;
  if(Object.keys(_pl.lock).length) body.lock=_pl.lock;
  fetch('/v1/planner/genera',{method:'POST',headers:_plIdentita({'Content-Type':'application/json'}),body:JSON.stringify(body)})
    .then(function(r){return r.json();})
    .then(function(j){ _pl.risposta=j; _plReRender(); })
    .catch(function(){ _pl.risposta={errore:true}; _plReRender(); });
};

// Allergeni esclusi: testi in tre lingue (revisore 23/12). La pagina è in italiano; queste righe
// seguono la lingua SCELTA dall'utente (?lang= o la chiave «matter_lang» di tutta l'app), altrimenti it.
function _plLingua(){
  var ok=['it','en','es'];
  try{
    var u=new URLSearchParams(location.search).get('lang'); if(ok.indexOf(u)>=0) return u;
    var s=localStorage.getItem('matter_lang'); if(ok.indexOf(s)>=0) return s;
  }catch(err){}
  return 'it';
}
function _plN(n,uno,tanti){ return n===1?uno:n+' '+tanti; }
var _PL_ALL_T={
  it:{ titolo:'Allergeni esclusi', rigorosa_on:'modalità rigorosa',
       interruttore:'Modalità rigorosa: togli anche i piatti non verificati',
       interruttore_sub:'Spenta: i piatti con un allergene possibile o con dati insufficienti restano nel menu, segnati «non verificato».',
       certi:function(n){ return n===1?'1 piatto escluso perché contiene un allergene escluso.':n+' piatti esclusi perché contengono un allergene escluso.'; },
       nv:function(n,p,i,rig){ return _plN(n,'1 piatto non verificato','piatti non verificati')+' ('+p+' per possibile presenza, '+i+' per dati insufficienti): '
            +(rig?'esclusi anche loro (modalità rigorosa).':'restano nel menu, segnati «non verificato».'); },
       segno:'non verificato', possibile:'possibile', non_riconosciuto:'ingrediente non riconosciuto', composto:'prodotto composto',
       solo_nome:'mancano gli ingredienti', altri:'altri',
       nota:'Controllo basato sui dati disponibili: non garantisce l\'assenza di contaminazioni crociate. Non è una certificazione di sicurezza alimentare.' },
  en:{ titolo:'Allergens excluded', rigorosa_on:'strict mode',
       interruttore:'Strict mode: also remove dishes that are not verified',
       interruttore_sub:'Off: dishes with a possible allergen or with insufficient data stay in the menu, marked «not verified».',
       certi:function(n){ return n===1?'1 dish excluded because it contains an excluded allergen.':n+' dishes excluded because they contain an excluded allergen.'; },
       nv:function(n,p,i,rig){ return _plN(n,'1 dish not verified','dishes not verified')+' ('+p+' possible presence, '+i+' insufficient data): '
            +(rig?'excluded too (strict mode).':'they stay in the menu, marked «not verified».'); },
       segno:'not verified', possibile:'possible', non_riconosciuto:'ingredient not recognised', composto:'compound product',
       solo_nome:'ingredients missing', altri:'more',
       nota:'Check based on the available data: it does not guarantee the absence of cross-contamination. It is not a food safety certification.' },
  es:{ titolo:'Alérgenos excluidos', rigorosa_on:'modo estricto',
       interruttore:'Modo estricto: quita también los platos no verificados',
       interruttore_sub:'Desactivado: los platos con un alérgeno posible o con datos insuficientes se quedan en el menú, marcados «no verificado».',
       certi:function(n){ return n===1?'1 plato excluido porque contiene un alérgeno excluido.':n+' platos excluidos porque contienen un alérgeno excluido.'; },
       nv:function(n,p,i,rig){ return _plN(n,'1 plato no verificado','platos no verificados')+' ('+p+' por posible presencia, '+i+' por datos insuficientes): '
            +(rig?'excluidos también (modo estricto).':'se quedan en el menú, marcados «no verificado».'); },
       segno:'no verificado', possibile:'posible', non_riconosciuto:'ingrediente no reconocido', composto:'producto compuesto',
       solo_nome:'faltan los ingredientes', altri:'más',
       nota:'Control basado en los datos disponibles: no garantiza la ausencia de contaminación cruzada. No es una certificación de seguridad alimentaria.' }
};
window._PL_ALL_T=_PL_ALL_T;
// motivo breve di un piatto non verificato: «possibile crostacei (surimi); ingrediente non riconosciuto: gochujang»
function _plMotivoNv(v, L){
  var T=_PL_ALL_T[L], pezzi=[];
  if(!v) return '';
  (v.possibili||[]).forEach(function(p){ pezzi.push(T.possibile+' '+String(p[L]||p.nome||'').toLowerCase()+' ('+p.termine+')'); });
  var gruppi={};
  (v.ingredienti||[]).forEach(function(i){ (gruppi[i.tipo]=gruppi[i.tipo]||[]).push(i.ingrediente); });
  ['non_riconosciuto','composto','solo_nome'].forEach(function(k){
    var g=gruppi[k]; if(!g) return;
    if(k==='solo_nome'){ pezzi.push(T.solo_nome); return; }
    pezzi.push(T[k]+': '+g.slice(0,2).join(', ')+(g.length>2?' (+'+(g.length-2)+' '+T.altri+')':''));
  });
  return pezzi.join('; ');
}
window._plMotivoNv=_plMotivoNv;
// Food cost mancante (giro 23/12): al posto di «n.d.» il MOTIVO, come nel calcolatore (#842):
// prezzo mancante / dose mancante, con le righe e il totale PARZIALE dichiarato come tale.
var _PL_FC_T={
  it:{ prezzo_mancante:'prezzo mancante', dose_mancante:'dose mancante', dose_e_prezzo_mancanti:'dose e prezzo mancanti',
       troppo_pochi_dati:'dati insufficienti', senza_ingredienti:'ingredienti mancanti',
       senza_prezzo:'senza prezzo', senza_dose:'senza dose', parziale:'totale parziale, solo le righe con prezzo e dose',
       non_costo:'non è il costo del piatto', altri:'altri',
       legenda:'Food cost reale dagli ingredienti · <b>*</b> = parziale (alcune righe senza prezzo o dose) · dove il costo manca è scritto perché: <b>prezzo mancante</b> o <b>dose mancante</b>. Prezzi: il tuo listino quando c&#39;è, altrimenti nodi del grafo + ISMEA 2024-2025 (orientativi). Vedi l&#39;analisi per la fonte.',
       an_senza:'Senza food cost', an_portate:'Portata corretta', an_portate_v:function(n,f){ return n+' piatti'+(f?' ('+f+' basi o salse fuori dal menu)':''); } },
  en:{ prezzo_mancante:'price missing', dose_mancante:'amount missing', dose_e_prezzo_mancanti:'amount and price missing',
       troppo_pochi_dati:'not enough data', senza_ingredienti:'ingredients missing',
       senza_prezzo:'no price', senza_dose:'no amount', parziale:'partial total, only lines with price and amount',
       non_costo:'not the dish cost', altri:'more',
       legenda:'Real food cost from the ingredients · <b>*</b> = partial (some lines without price or amount) · where the cost is missing, the reason is shown: <b>price missing</b> or <b>amount missing</b>. Prices: your price list when there is one, otherwise graph nodes + ISMEA 2024-2025 (indicative). See the analysis for the source.',
       an_senza:'Without food cost', an_portate:'Course corrected', an_portate_v:function(n,f){ return n+' dishes'+(f?' ('+f+' bases or sauces left out of the menu)':''); } },
  es:{ prezzo_mancante:'falta el precio', dose_mancante:'falta la cantidad', dose_e_prezzo_mancanti:'faltan cantidad y precio',
       troppo_pochi_dati:'datos insuficientes', senza_ingredienti:'faltan los ingredientes',
       senza_prezzo:'sin precio', senza_dose:'sin cantidad', parziale:'total parcial, solo las líneas con precio y cantidad',
       non_costo:'no es el costo del plato', altri:'más',
       legenda:'Food cost real de los ingredientes · <b>*</b> = parcial (algunas líneas sin precio o cantidad) · donde falta el costo se indica por qué: <b>falta el precio</b> o <b>falta la cantidad</b>. Precios: tu lista cuando la hay, si no nodos del grafo + ISMEA 2024-2025 (orientativos). Mira el análisis para la fuente.',
       an_senza:'Sin food cost', an_portate:'Plato recolocado', an_portate_v:function(n,f){ return n+' platos'+(f?' ('+f+' bases o salsas fuera del menú)':''); } }
};
window._PL_FC_T=_PL_FC_T;
function _plElenco(lista, T){
  lista=lista||[]; if(!lista.length) return '';
  return lista.slice(0,3).join(', ')+(lista.length>3?' (+'+(lista.length-3)+' '+T.altri+')':'');
}
// etichetta al posto del costo e riga del perché, per un piatto senza food cost
function _plFcMancante(sp, L){
  var T=_PL_FC_T[L]||_PL_FC_T.it;
  var etichetta=T[sp.food_cost_motivo]||T.troppo_pochi_dati, pezzi=[];
  if((sp.food_cost_senza_prezzo||[]).length) pezzi.push(T.senza_prezzo+': '+_plElenco(sp.food_cost_senza_prezzo, T));
  if((sp.food_cost_senza_dose||[]).length) pezzi.push(T.senza_dose+': '+_plElenco(sp.food_cost_senza_dose, T));
  if(sp.food_cost_totale_parziale!=null) pezzi.push(T.parziale+' '+_plEuro(sp.food_cost_totale_parziale)+' — '+T.non_costo);
  return { etichetta:etichetta, perche:pezzi.join(' · ') };
}
window._plFcMancante=_plFcMancante;
function _plInterruttore(){
  var T=_PL_ALL_T[_plLingua()];
  return '<label class="pl-rigorosa"><input type="checkbox" id="pl-rigorosa"'+(_pl.rigorosa?' checked':'')+'>'
    + '<span><span class="pl-rigorosa-t">'+T.interruttore+'</span><span class="pl-rigorosa-sub">'+T.interruttore_sub+'</span></span></label>';
}

// ── SCHERMATA 3: CALENDARIO ──
function _plStep3(){
  var e=_escV, d=_pl.risposta;
  if(!d || d.errore) return '<div class="pl-head pl-head3"><span class="pl-eyebrow">◎ IL CALENDARIO</span></div><div class="vista-empty">Errore nella generazione. <button class="pl-btn" onclick="_plStep(2)">Torna alle regole</button></div>';
  var cal=d.calendario||[];
  var ea=(d.meta_config||{}).esclusione_allergeni||{}, rigaAll='', L=_plLingua(), T=_PL_ALL_T[L];
  if(ea.allergeni && ea.allergeni.length){
    // tre stati (revisore 23/12): certo -> fuori; non verificato -> resta segnato (fuori solo in
    // modalità rigorosa); il resto entra, senza nessuna etichetta positiva. La nota resta sempre accanto.
    var nomiAll=ea.allergeni.map(function(x){ return String(x[L]||x.nome||'').toLowerCase(); }).join(', ');
    rigaAll='<div class="pl-cal-allergeni" role="status" lang="'+L+'">'
      + '<div class="pl-all-titolo">'+T.titolo+' ('+e(nomiAll)+')'+(ea.modalita_rigorosa?' · '+T.rigorosa_on:'')+'</div>'
      + '<div class="pl-all-certi">'+T.certi(ea.esclusi_allergene_certo||0)+'</div>'
      + '<div class="pl-all-nv">'+T.nv(ea.non_verificati||0, ea.non_verificati_per_possibile_presenza||0,
                                       ea.non_verificati_per_dati_insufficienti||0, !!ea.modalita_rigorosa)+'</div>'
      + '<div class="pl-all-nota">'+T.nota+'</div></div>';
  }
  var giorni=cal.map(function(g){
    // food cost REALE: null = nessun prezzo disponibile (dichiarato, non riempito); * = parziale
    var fcGiornoTxt=(g.food_cost_giorno!=null? '€'+g.food_cost_giorno+(g.food_cost_giorno_parziale?'*':'') : 'n.d.');
    var piatti=(g.slot_piatti||[]).map(function(sp){
      var fcP, fcPerche='';
      if(sp.food_cost_teorico!=null){ fcP='€'+sp.food_cost_teorico+(sp.food_cost_parziale?'*':''); }
      else { var fm=_plFcMancante(sp, L); fcP='<span class="pl-fc-manca">'+e(fm.etichetta)+'</span>';
             if(fm.perche) fcPerche='<div class="pl-fc-perche" lang="'+L+'">'+e(fm.perche)+'</div>'; }
      var nv=(sp.allergeni_stato==='non_verificata')
        ? '<div class="pl-nv"><span class="pl-nv-segno">'+T.segno+'</span> <span class="pl-nv-motivo">'+e(_plMotivoNv(sp.allergeni_verifica, L))+'</span></div>' : '';
      return '<div class="pl-piatto'+(nv?' pl-piatto-nv':'')+'"><span class="pl-piatto-portata">'+e(sp.portata)+'</span><span class="pl-piatto-nome">'+e(sp.nome||'')+'</span><span class="pl-piatto-fc">'+fcP+'</span>'+fcPerche+nv+'</div>';
    }).join('');
    return '<div class="pl-giorno'+(g.sfora_budget?' sfora':'')+'">'
      + '<div class="pl-giorno-top"><span class="pl-giorno-n">Giorno '+g.giorno_index+'</span><span class="pl-giorno-fc'+(g.sfora_budget?' sfora':'')+'">'+fcGiornoTxt+'</span></div>'
      + piatti + '</div>';
  }).join('');
  return '<div class="pl-head pl-head3"><span class="pl-eyebrow">◎ IL CALENDARIO</span><span class="pl-ricetta-lab">'+_pl.giorni+' GIORNI</span></div>'
    + '<div class="pl-cal-sommario">'+_pl.slot.length+' portate/giorno · '+(_pl.budget!=null?'target €'+_pl.budget:'nessun budget')+'</div>'
    + rigaAll
    + '<div class="pl-cal">'+giorni+'</div>'
    + '<div class="pl-cal-nota" lang="'+L+'" style="font-size:11.5px;opacity:.7;margin:6px 2px 12px;line-height:1.5">'+(_PL_FC_T[L]||_PL_FC_T.it).legenda+'</div>'
    + '<button class="pl-genera-btn" onclick="_plGenera()">↻ Rigenera</button>'
    + '<button class="pl-analisi-btn" onclick="_plStep(4)">Vedi l\'analisi →</button>'
    + '<button class="pl-ottimizza-btn" onclick="_plOttimizza()">◎ Ottimizza con Matter</button>';
}

// ── SCHERMATA 4: ANALISI ──
function _plStep4(){
  var e=_escV, d=_pl.risposta||{}, a=d.analisi||{}, L=_plLingua(), TF=_PL_FC_T[L]||_PL_FC_T.it;
  var pc=(d.meta_config||{}).portate_corrette||{};
  var perMot=a.food_cost_senza_per_motivo||{}, motTxt=Object.keys(perMot).map(function(k){ return perMot[k]+' '+(TF[k]||k); }).join(', ');
  var righe=[
    ['Piatti totali', a.n_piatti_totali!=null?a.n_piatti_totali:'—', false],
    ['Piatti unici (varietà)', a.piatti_unici!=null?a.piatti_unici:'—', false],
    ['Food cost medio/giorno', a.food_cost_medio_giorno_eur!=null?'€'+a.food_cost_medio_giorno_eur:'n.d.', true],
    ['Food cost totale periodo', a.food_cost_totale_periodo_eur!=null?'€'+a.food_cost_totale_periodo_eur:'n.d.', true],
    ['Piatti con food cost', (a.food_cost_piatti_con_prezzo!=null? a.food_cost_piatti_con_prezzo+' su '+a.n_piatti_totali : '—'), false],
    ['Food cost parziale', (a.food_cost_piatti_parziali!=null? a.food_cost_piatti_parziali+' piatti' : '—'), false]
  ];
  if(motTxt) righe.push([TF.an_senza, motTxt, false]);
  if(pc.spostati) righe.push([TF.an_portate, TF.an_portate_v(pc.spostati, pc.fuori_dal_menu||0), false]);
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
