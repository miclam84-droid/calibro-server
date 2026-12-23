/* PONTE VERSO CHIEDI (fase 1, revisore 12/12)
   Porta un testo a /chiedi-nuovo SENZA metterlo nell'indirizzo: niente dati di calcolo
   o domande nella cronologia del browser, nei log del server o nei referrer.
   Usa sessionStorage (resta in questa scheda, sparisce alla chiusura) e viene letto
   una sola volta dalla pagina di Chiedi, che lo cancella subito.
   invia=false → il testo compare nel campo, modificabile; parte solo se l'utente preme Chiedi.
   indirizzo (facoltativo) → pagina di arrivo, deve iniziare con "/chiedi-nuovo" (es. con
   ?strumento=… per il chip del calcolatore). Senza, si va a "/chiedi-nuovo" come prima. */
(function(){
  "use strict";
  var CHIAVE = "matter_chiedi_seme";
  window.MatterPonte = {
    vai: function(testo, invia, indirizzo){
      var dove = (typeof indirizzo === "string" && indirizzo.indexOf("/chiedi-nuovo") === 0) ? indirizzo : "/chiedi-nuovo";
      testo = String(testo || "").trim().slice(0, 1200);
      if(!testo){ location.href = dove; return; }
      try{
        sessionStorage.setItem(CHIAVE, JSON.stringify({ t: testo, invia: !!invia, ts: Date.now() }));
      }catch(e){}
      location.href = dove;
    },
    // usato da chat-nuovo.html: legge e cancella. Scade dopo 10 minuti.
    prendi: function(){
      try{
        var raw = sessionStorage.getItem(CHIAVE);
        sessionStorage.removeItem(CHIAVE);
        if(!raw) return null;
        var o = JSON.parse(raw);
        if(!o || !o.t || (Date.now() - (o.ts || 0)) > 600000) return null;
        return o;
      }catch(e){ return null; }
    }
  };
})();
