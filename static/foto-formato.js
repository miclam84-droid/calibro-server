/* Revisione interna #879, quinto giro (P1-2): foto dell'iPhone in HEIC.
   Gli input delle foto dichiarano accept="image/jpeg,image/png,image/webp" (JPEG per primo): con una lista esplicita
   Safari converte l'HEIC nel primo tipo della lista (JPEG); con "image/*" l'HEIC arrivava così com'era e il server
   rispondeva «Formato non supportato». Lo scatto dalla fotocamera (input con capture) arriva già in JPEG.
   Questa è solo la rete per i file che arrivano comunque in HEIC (per esempio scelti con File): un messaggio
   chiaro PRIMA dell'invio, nella lingua della pagina. Nessun formato da scegliere per chi scatta. */
(function () {
  "use strict";
  var MESSAGGIO_HEIC = {
    it: "Questa foto è in HEIC, che non posso leggere. Su iPhone: Impostazioni › Fotocamera › Formati › Più compatibile, oppure scegli la foto dalla Galleria.",
    en: "This photo is in HEIC, which I can't read. On iPhone: Settings › Camera › Formats › Most Compatible, or choose the photo from the Gallery.",
    es: "Esta foto está en HEIC, que no puedo leer. En iPhone: Ajustes › Cámara › Formatos › Más compatible, o elige la foto de la Galería."
  };
  function eHeic(file) {
    if (!file) return false;
    var tipo = String(file.type || "").toLowerCase();
    var nome = String(file.name || "").toLowerCase();
    return /^image\/hei[cf]/.test(tipo) || /\.hei[cf]$/.test(nome);
  }
  function qualcunoHeic(files) {
    if (!files) return false;
    for (var i = 0; i < files.length; i++) { if (eHeic(files[i])) return true; }
    return false;
  }
  function messaggioHeic(lang) {
    return MESSAGGIO_HEIC[lang] || MESSAGGIO_HEIC.it;
  }
  window.FotoFormato = {
    ACCETTA: "image/jpeg,image/png,image/webp",
    eHeic: eHeic,
    qualcunoHeic: qualcunoHeic,
    messaggioHeic: messaggioHeic
  };
})();
