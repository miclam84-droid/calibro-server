/* numero.js — lettura sicura dei numeri scritti dall'utente (PR virgola decimale, revisore 13/12).
 *
 * Perché esiste: i campi <input type="number"> scartavano la virgola senza avviso
 * ("650,5" diventava 6505, "12,5" diventava 125) e "1.250" all'italiana arrivava come 1,25.
 * Regola del revisore: un valore non valido produce un errore visibile, mai un risultato
 * apparentemente attendibile.
 *
 * Regole di lettura (MatterNumero.leggi):
 *  - virgola e punto valgono entrambi come separatore decimale: "12,5" = "12.5" = 12,5;
 *  - con entrambi i segni ("1.250,5" o "1,250.5") l'ultimo è il decimale, l'altro separa le migliaia
 *    e deve stare a gruppi di 3 cifre, altrimenti errore;
 *  - un solo separatore seguito da esattamente 3 cifre, con parte intera diversa da 0 ("1.250", "2,500")
 *    è ambiguo (mille duecentocinquanta o uno virgola venticinque?): errore, mai una scelta silenziosa;
 *  - lo stesso separatore ripetuto ("1.250.000") vale come migliaia, se i gruppi sono di 3 cifre;
 *  - segno: "+" o "-" (anche il segno meno tipografico) solo all'inizio; il negativo è un errore,
 *    salvo campi con min < 0 o data-negativo="ammesso" (es. una misura libera che può essere -18 °C);
 *  - spazi interni, lettere o altri simboli: errore;
 *  - campo vuoto: errore "manca il valore", salvo campi con data-vuoto="ammesso" (es. idratazione "auto").
 * Non fa controlli di plausibilità (intervalli): quelli sono il blocco B dei calcolatori.
 */
(function(){
  var MSG = {
    vuoto:     {it:'Manca il valore.', en:'The value is missing.', es:'Falta el valor.'},
    nonNum:    {it:'Non è un numero. Usa solo cifre e, per i decimali, la virgola o il punto.', en:'Not a number. Use digits only and a comma or a point for decimals.', es:'No es un número. Usa solo cifras y, para los decimales, la coma o el punto.'},
    ambiguo:   {it:'Non è chiaro: «%s» può voler dire migliaia o decimali. Scrivi il numero senza separatore delle migliaia (es. 1250) oppure con due cifre decimali (es. 1,25).', en:'Unclear: "%s" could mean thousands or decimals. Write it without a thousands separator (e.g. 1250) or with two decimals (e.g. 1.25).', es:'No está claro: «%s» puede significar miles o decimales. Escríbelo sin separador de miles (ej. 1250) o con dos decimales (ej. 1,25).'},
    formato:   {it:'Formato non chiaro. Scrivi il numero senza separatore delle migliaia, con la virgola per i decimali (es. 1250,5).', en:'Unclear format. Write the number without a thousands separator, with a comma or point for decimals (e.g. 1250.5).', es:'Formato no claro. Escribe el número sin separador de miles, con la coma para los decimales (ej. 1250,5).'},
    negativo:  {it:'Qui non è ammesso un valore negativo.', en:'A negative value is not allowed here.', es:'Aquí no se admite un valor negativo.'}
  };

  function testo(chiave, arg){
    var o = MSG[chiave];
    var t = (typeof window._L === 'function') ? window._L(o) : o.it;
    return arg != null ? t.replace('%s', arg) : t;
  }

  // gruppi delle migliaia validi: primo gruppo 1-3 cifre, i successivi esattamente 3
  function gruppiValidi(parti){
    if(!/^[0-9]{1,3}$/.test(parti[0])) return false;
    for(var i=1;i<parti.length;i++){ if(!/^[0-9]{3}$/.test(parti[i])) return false; }
    return true;
  }

  // leggi(testo, opzioni) → {ok:true, valore:Number|null} oppure {ok:false, codice, errore}
  // opzioni: {vuotoAmmesso:bool, negativoAmmesso:bool}
  function leggi(grezzo, opz){
    opz = opz || {};
    var s = (grezzo == null ? '' : String(grezzo)).replace(/^\s+|\s+$/g, '');
    if(s === ''){
      return opz.vuotoAmmesso ? {ok:true, valore:null} : {ok:false, codice:'vuoto', errore:testo('vuoto')};
    }
    var segno = 1;
    var c0 = s.charAt(0);
    if(c0 === '+' || c0 === '-' || c0 === '−'){ if(c0 !== '+') segno = -1; s = s.slice(1); }
    if(!/^[0-9.,]+$/.test(s) || !/[0-9]/.test(s)){
      return {ok:false, codice:'nonNum', errore:testo('nonNum')};
    }
    var nPunti = (s.match(/\./g)||[]).length, nVirg = (s.match(/,/g)||[]).length;
    var intero, decimali = '';
    if(nPunti === 0 && nVirg === 0){
      intero = s;
    } else if(nPunti > 0 && nVirg > 0){
      // entrambi: l'ultimo è il decimale e deve comparire una sola volta
      var dec = s.lastIndexOf('.') > s.lastIndexOf(',') ? '.' : ',';
      var mil = dec === '.' ? ',' : '.';
      if((dec === '.' ? nPunti : nVirg) !== 1) return {ok:false, codice:'formato', errore:testo('formato')};
      var p = s.split(dec);
      if(!gruppiValidi(p[0].split(mil))) return {ok:false, codice:'formato', errore:testo('formato')};
      intero = p[0].split(mil).join(''); decimali = p[1];
    } else {
      var sep = nPunti > 0 ? '.' : ',';
      var parti = s.split(sep);
      if(parti.length > 2){
        // stesso separatore ripetuto: migliaia
        if(!gruppiValidi(parti)) return {ok:false, codice:'formato', errore:testo('formato')};
        intero = parti.join('');
      } else {
        var a = parti[0], b = parti[1];
        if(b.length === 3 && /^[1-9][0-9]{0,2}$/.test(a)){
          return {ok:false, codice:'ambiguo', errore:testo('ambiguo', (segno<0?'-':'')+s)};
        }
        intero = a; decimali = b;
      }
    }
    var v = Number((intero === '' ? '0' : intero) + (decimali !== '' ? '.' + decimali : ''));
    if(!isFinite(v)) return {ok:false, codice:'nonNum', errore:testo('nonNum')};
    v = segno * v;
    if(v < 0 && !opz.negativoAmmesso) return {ok:false, codice:'negativo', errore:testo('negativo')};
    if(v === 0) v = 0; // niente -0
    return {ok:true, valore:v};
  }

  // ---- marcatura visibile dell'errore sul campo ----
  var STILE_ID = 'matter-numero-stile';
  function stile(){
    if(document.getElementById(STILE_ID)) return;
    var st = document.createElement('style'); st.id = STILE_ID;
    // il colore non dipende dal tema dichiarato (alcune pagine sono scure anche col telefono in chiaro):
    // lo sceglie segnala() leggendo lo sfondo reale dietro al campo.
    st.textContent =
      'input.num-err{outline:2px solid var(--num-err,#b3261e);outline-offset:1px}' +
      '.num-msg{color:var(--num-err,#b3261e);font-size:13px;line-height:1.4;margin:6px 0 0;font-weight:500;flex-basis:100%}';
    (document.head || document.documentElement).appendChild(st);
  }
  // sfondo reale: primo antenato con colore di fondo non trasparente; luminanza < 0,4 → scuro
  function sfondoScuro(el){
    for(var n = el; n && n.nodeType === 1; n = n.parentElement){
      var m = (getComputedStyle(n).backgroundColor || '').match(/rgba?\(([^)]+)\)/);
      if(!m) continue;
      var c = m[1].split(',').map(function(x){ return parseFloat(x); });
      if(c.length > 3 && c[3] === 0) continue;
      var lin = function(v){ v /= 255; return v <= 0.03928 ? v/12.92 : Math.pow((v+0.055)/1.055, 2.4); };
      return (0.2126*lin(c[0]) + 0.7152*lin(c[1]) + 0.0722*lin(c[2])) < 0.4;
    }
    return window.matchMedia && matchMedia('(prefers-color-scheme: dark)').matches;
  }
  function contenitore(el){ return el.closest('.inp') || el.closest('label') || el; }
  function msgEl(el){
    var c = contenitore(el), n = c.nextElementSibling;
    return (n && n.classList && n.classList.contains('num-msg') && n.getAttribute('data-per') === (el.id || el.dataset.k || '')) ? n : null;
  }
  function segnala(el, errore){
    stile();
    el.classList.add('num-err'); el.setAttribute('aria-invalid', 'true');
    var m = msgEl(el);
    if(!m){
      m = document.createElement('p'); m.className = 'num-msg'; m.setAttribute('role', 'alert');
      m.setAttribute('data-per', el.id || el.dataset.k || '');
      var c = contenitore(el); c.parentNode.insertBefore(m, c.nextSibling);
    }
    var col = sfondoScuro(contenitore(el)) ? '#ffb4ab' : '#b3261e';   // contrasto ≥ 4,5:1 su fondi scuri e chiari
    el.style.setProperty('--num-err', col); m.style.setProperty('--num-err', col);
    m.textContent = errore;
  }
  function pulisci(el){
    el.classList.remove('num-err'); el.removeAttribute('aria-invalid'); el.style.removeProperty('--num-err');
    var m = msgEl(el); if(m) m.parentNode.removeChild(m);
  }

  // opzioni lette dal campo: data-vuoto="ammesso"; negativo ammesso solo se min < 0 oppure data-negativo="ammesso"
  function opzioniDa(el){
    var min = el.getAttribute('min');
    return {
      vuotoAmmesso: el.getAttribute('data-vuoto') === 'ammesso',
      negativoAmmesso: el.getAttribute('data-negativo') === 'ammesso' || (min !== null && min !== '' && Number(min) < 0)
    };
  }

  // campo(el) → {ok, valore} e marca/smarca l'errore sul campo
  function campo(el){
    var r = leggi(el.value, opzioniDa(el));
    if(r.ok) pulisci(el); else segnala(el, r.errore);
    return r;
  }

  // campi(lista) → {ok, valori:{chiave:valore}, primo:el con errore}; chiave = data-k o id
  function campi(lista){
    var ok = true, valori = {}, primo = null;
    Array.prototype.forEach.call(lista, function(el){
      var r = campo(el);
      if(r.ok) valori[el.dataset.k || el.id] = r.valore;
      else { ok = false; if(!primo) primo = el; }
    });
    if(primo){ try{ primo.focus({preventScroll:false}); }catch(e){} }
    return {ok:ok, valori:valori, primo:primo};
  }

  window.MatterNumero = {leggi:leggi, campo:campo, campi:campi, pulisci:pulisci, segnala:segnala};
})();
