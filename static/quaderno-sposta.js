/* QUADERNO-SPOSTA — dati scritti SENZA accesso su questo telefono → account, solo con il sì.
   Revisore 23/12 (PR #835 giro 2): su un telefono condiviso quei dati possono essere di un'altra
   persona, quindi non passano mai da soli all'account di chi accede. Dalla PR misure-consenso la
   stessa domanda copre anche le misure della Memoria del banco e lo stato dei fenomeni del Mirino
   (prima passavano da sole al login). Usato da /account, /quaderno e /banco/profilo.
     MatterQuadernoSposta.monta(contenitore, {sempre:bool, dopo:function(spostate){}, classeSi, classeNo})
   - chiede al server quanti dati anonimi ha questo telefono (GET /v1/quaderno2/dispositivo);
   - se ce ne sono, mostra il riquadro con il conteggio per tipo, le prime voci e due pulsanti:
       «Sì, sono miei: spostali» → POST /v1/quaderno2/dispositivo/sposta con gli id esatti
         dell'anteprima (Quaderno + misure + stato), token nell'intestazione;
       «No, lasciali su questo telefono» → ricordato qui (localStorage), per questo account e
         questo insieme di dati: la domanda non torna a ogni pagina;
   - sempre:true (pagina Account): dopo un «no» resta una riga con il pulsante per spostarli dopo.
   Con sole voci del Quaderno i testi restano quelli della PR #835.
   Non crea un device_id: se il telefono non ne ha uno, non ha dati anonimi. */
(function () {
  "use strict";
  var K_NO = "matter_qd_sposta_no";   // {"<id account>": "<firma dei dati rifiutati>"}
  // firma = impronta dell'insieme di id (dal server): serve SOLO a ricordare il «no» e a rifare la
  // domanda se compaiono dati nuovi. Il «sì» manda gli id esatti dell'anteprima (revisore, giro 3).

  function L(o) { return (typeof window._L === "function") ? window._L(o) : (o[window._lang || "it"] || o.it); }
  function esc(s) { return String(s == null ? "" : s).replace(/[&<>"]/g, function (c) { return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]; }); }
  function leggi(k) { try { return localStorage.getItem(k) || ""; } catch (e) { return ""; } }
  function intestazioni(extra) {
    var h = { "Accept": "application/json" };
    var d = leggi("matter_device_id"), t = leggi("matter_token");
    if (d && /^[0-9a-fA-F-]{36}$/.test(d)) h["X-Device-Id"] = d;
    if (t) h["X-Token"] = t;
    if (extra) for (var k in extra) h[k] = extra[k];
    return h;
  }
  function rifiuti() { try { return JSON.parse(leggi(K_NO) || "{}") || {}; } catch (e) { return {}; } }
  function segnaRifiuto(account, firma) {
    var r = rifiuti(); r[account] = firma;
    try { localStorage.setItem(K_NO, JSON.stringify(r)); } catch (e) {}
  }
  function togliRifiuto(account) {
    var r = rifiuti(); delete r[account];
    try { localStorage.setItem(K_NO, JSON.stringify(r)); } catch (e) {}
  }
  function data(iso) {
    try { var d = new Date(iso); if (isNaN(d)) return "";
      var loc = (window._lang === "en") ? "en-GB" : (window._lang === "es" ? "es-ES" : "it-IT");
      return d.toLocaleDateString(loc, { day: "2-digit", month: "short", year: "numeric" });
    } catch (e) { return ""; }
  }

  function lingua() { return window._lang === "en" ? "en" : (window._lang === "es" ? "es" : "it"); }
  function unisci(parti) {
    var e = { it: " e ", en: " and ", es: " y " }[lingua()];
    return parti.length < 2 ? (parti[0] || "") : parti.slice(0, -1).join(", ") + e + parti[parti.length - 1];
  }
  // «3 voci del Quaderno», «5 misure della Memoria del banco», «lo stato di 2 fenomeni del Mirino»
  var P = {
    q: function (n) { return n === 1 ? L({ it: "1 voce del Quaderno", en: "1 Notebook entry", es: "1 entrada del Cuaderno" })
      : L({ it: n + " voci del Quaderno", en: n + " Notebook entries", es: n + " entradas del Cuaderno" }); },
    m: function (n) { return n === 1 ? L({ it: "1 misura della Memoria del banco", en: "1 Bench memory measurement", es: "1 medida de la Memoria de la mesa" })
      : L({ it: n + " misure della Memoria del banco", en: n + " Bench memory measurements", es: n + " medidas de la Memoria de la mesa" }); },
    s: function (n) { return n === 1 ? L({ it: "lo stato di 1 fenomeno del Mirino (studiato o misurato)", en: "the status of 1 phenomenon in the Sight (studied or measured)", es: "el estado de 1 fenómeno de la Mira (estudiado o medido)" })
      : L({ it: "lo stato di " + n + " fenomeni del Mirino (studiati o misurati)", en: "the status of " + n + " phenomena in the Sight (studied or measured)", es: "el estado de " + n + " fenómenos de la Mira (estudiados o medidos)" }); }
  };
  function conteggi(nq, nm, ns) {
    var p = [];
    if (nq) p.push(P.q(nq));
    if (nm) p.push(P.m(nm));
    if (ns) p.push(P.s(ns));
    return unisci(p);
  }
  function numeri(d) { return { q: d.n || 0, m: (d.misure && d.misure.n) || 0, s: (d.stati && d.stati.n) || 0 }; }

  // T(solo_quaderno): con sole voci del Quaderno i testi della PR #835; altrimenti «dati», al maschile
  var T = {
    domanda: function (k) {
      if (!k.m && !k.s) return k.q === 1
        ? L({ it: "Su questo telefono c'è 1 voce del Quaderno scritta senza accesso. Vuoi spostarla sul tuo account?",
              en: "This phone has 1 Notebook entry written without signing in. Do you want to move it to your account?",
              es: "En este teléfono hay 1 entrada del Cuaderno escrita sin iniciar sesión. ¿Quieres pasarla a tu cuenta?" })
        : L({ it: "Su questo telefono ci sono " + k.q + " voci del Quaderno scritte senza accesso. Vuoi spostarle sul tuo account?",
              en: "This phone has " + k.q + " Notebook entries written without signing in. Do you want to move them to your account?",
              es: "En este teléfono hay " + k.q + " entradas del Cuaderno escritas sin iniciar sesión. ¿Quieres pasarlas a tu cuenta?" });
      var c = conteggi(k.q, k.m, k.s);
      return L({ it: "Su questo telefono ci sono dati salvati senza accesso: " + c + ". Vuoi spostarli sul tuo account?",
                 en: "This phone has data saved without signing in: " + c + ". Do you want to move it to your account?",
                 es: "En este teléfono hay datos guardados sin iniciar sesión: " + c + ". ¿Quieres pasarlos a tu cuenta?" });
    },
    nota: function (g) { return g
      ? L({ it: "Se il telefono è condiviso, potrebbero essere di un'altra persona: spostali solo se sono tuoi.",
            en: "If the phone is shared, they may belong to someone else: move them only if they are yours.",
            es: "Si el teléfono es compartido, podrían ser de otra persona: pásalos solo si son tuyos." })
      : L({ it: "Se il telefono è condiviso, potrebbero essere di un'altra persona: spostale solo se sono tue.",
            en: "If the phone is shared, they may belong to someone else: move them only if they are yours.",
            es: "Si el teléfono es compartido, podrían ser de otra persona: pásalas solo si son tuyas." }); },
    altre: function (k) { return L({ it: "e altre " + k, en: "and " + k + " more", es: "y " + k + " más" }); },
    banco: function (fen, altri) {
      var nomi = fen.join(", ") + (altri ? L({ it: " e altri " + altri, en: " and " + altri + " more", es: " y " + altri + " más" }) : "");
      return L({ it: "Memoria del banco: ", en: "Bench memory: ", es: "Memoria de la mesa: " }) + nomi; },
    si: function (g) { return g ? L({ it: "Sì, sono miei: spostali", en: "Yes, they're mine: move them", es: "Sí, son míos: pásalos" })
      : L({ it: "Sì, sono mie: spostale", en: "Yes, they're mine: move them", es: "Sí, son mías: pásalas" }); },
    no: function (g) { return g ? L({ it: "No, lasciali su questo telefono", en: "No, leave them on this phone", es: "No, déjalos en este teléfono" })
      : L({ it: "No, lasciale su questo telefono", en: "No, leave them on this phone", es: "No, déjalas en este teléfono" }); },
    fatto: function (j) {
      var q = j.spostate || 0, m = j.spostate_misure || 0, s = j.spostati_stati || 0;
      if (!m && !s) return q === 1
        ? L({ it: "Fatto: 1 voce spostata sul tuo account.", en: "Done: 1 entry moved to your account.", es: "Hecho: 1 entrada pasada a tu cuenta." })
        : L({ it: "Fatto: " + q + " voci spostate sul tuo account.", en: "Done: " + q + " entries moved to your account.", es: "Hecho: " + q + " entradas pasadas a tu cuenta." });
      var c = conteggi(q, m, s);
      return L({ it: "Fatto: ho spostato sul tuo account " + c + ".", en: "Done: moved to your account: " + c + ".", es: "Hecho: he pasado a tu cuenta " + c + "." });
    },
    lasciate: function (g) { return g
      ? L({ it: "Restano su questo telefono, senza account. Puoi spostarli quando vuoi dalla pagina Account.",
            en: "They stay on this phone, without an account. You can move them any time from the Account page.",
            es: "Se quedan en este teléfono, sin cuenta. Puedes pasarlos cuando quieras desde la página Cuenta." })
      : L({ it: "Restano su questo telefono, senza account. Puoi spostarle quando vuoi dalla pagina Account.",
            en: "They stay on this phone, without an account. You can move them any time from the Account page.",
            es: "Se quedan en este teléfono, sin cuenta. Puedes pasarlas cuando quieras desde la página Cuenta." }); },
    restano: function (k) {
      if (!k.m && !k.s) return k.q === 1
        ? L({ it: "Su questo telefono resta 1 voce del Quaderno scritta senza accesso.", en: "1 Notebook entry written without signing in remains on this phone.", es: "En este teléfono queda 1 entrada del Cuaderno escrita sin iniciar sesión." })
        : L({ it: "Su questo telefono restano " + k.q + " voci del Quaderno scritte senza accesso.", en: k.q + " Notebook entries written without signing in remain on this phone.", es: "En este teléfono quedan " + k.q + " entradas del Cuaderno escritas sin iniciar sesión." });
      var c = conteggi(k.q, k.m, k.s);
      return L({ it: "Su questo telefono restano dati salvati senza accesso: " + c + ".",
                 en: "Data saved without signing in remains on this phone: " + c + ".",
                 es: "En este teléfono quedan datos guardados sin iniciar sesión: " + c + "." });
    },
    sposta_dopo: function (g) { return g ? L({ it: "Spostali sul mio account", en: "Move them to my account", es: "Pásalos a mi cuenta" })
      : L({ it: "Spostale sul mio account", en: "Move them to my account", es: "Pásalas a mi cuenta" }); },
    cambiate: function (g) { return g
      ? L({ it: "I dati di questo telefono sono cambiati: non ho spostato niente. Controlla di nuovo.", en: "This phone's data has changed: nothing was moved. Check again.", es: "Los datos de este teléfono han cambiado: no he pasado nada. Compruébalo de nuevo." })
      : L({ it: "Le voci di questo telefono sono cambiate: non ho spostato niente. Controlla di nuovo.", en: "This phone's entries have changed: nothing was moved. Check again.", es: "Las entradas de este teléfono han cambiado: no he pasado nada. Compruébalo de nuevo." }); },
    riprova: function () { return L({ it: "Riprova: un altro dispositivo sta spostando gli stessi dati. Non ho spostato niente.",
                                      en: "Try again: another device is moving the same data. Nothing was moved.",
                                      es: "Inténtalo de nuevo: otro dispositivo está pasando los mismos datos. No he pasado nada." }); },
    errore: function (g) { return g
      ? L({ it: "Non sono riuscito a spostarli: restano su questo telefono. Riprova.", en: "I couldn't move them: they stay on this phone. Try again.", es: "No he podido pasarlos: se quedan en este teléfono. Inténtalo de nuevo." })
      : L({ it: "Non sono riuscito a spostarle: restano su questo telefono. Riprova.", en: "I couldn't move them: they stay on this phone. Try again.", es: "No he podido pasarlas: se quedan en este teléfono. Inténtalo de nuevo." }); }
  };

  function monta(box, opz) {
    opz = opz || {};
    if (!box) return;
    box.hidden = true; box.innerHTML = "";
    if (!leggi("matter_token") || !leggi("matter_device_id")) return;
    fetch("/v1/quaderno2/dispositivo", { headers: intestazioni() })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d) { if (d) disegna(box, d, opz); })
      .catch(function () {});
  }

  // ricarica l'anteprima dal server e ridisegna; `prima` = html da tenere in testa (es. «Fatto»)
  function ricarica(box, opz, prima, avviso) {
    fetch("/v1/quaderno2/dispositivo", { headers: intestazioni() })
      .then(function (r) { return r.ok ? r.json() : null; })
      .then(function (d2) {
        if (!d2) return;
        disegna(box, d2, opz, prima);
        var e2 = box.querySelector("#qd-sposta-esito");
        if (avviso && e2) { e2.hidden = false; e2.textContent = avviso; }
      }).catch(function () {});
  }

  function disegna(box, d, opz, prima) {
    box.innerHTML = "";
    prima = prima || "";
    var k = numeri(d), tot = k.q + k.m + k.s, g = !!(k.m || k.s);
    if (!tot) { if (prima) { box.hidden = false; box.innerHTML = prima; } else box.hidden = true; return; }
    var rifiutata = rifiuti()[d.account] === d.firma;
    if (rifiutata && !opz.sempre) { box.hidden = true; return; }
    box.hidden = false;
    box.className = (box.className.replace(/\bqd-sposta\b/, "") + " qd-sposta").trim();
    if (rifiutata) {
      box.innerHTML = prima + '<p class="qd-sposta-t" id="qd-sposta-t">' + esc(T.restano(k)) + '</p>' +
        '<div class="qd-sposta-az"><button type="button" class="' + esc(opz.classeNo || "btn btn--ghost") + '" id="qd-sposta-dopo">' + esc(T.sposta_dopo(g)) + '</button></div>';
      box.querySelector("#qd-sposta-dopo").addEventListener("click", function () { togliRifiuto(d.account); disegna(box, d, opz); });
      return;
    }
    var li = (d.voci || []).map(function (v) {
      var dt = data(v.data);
      return "<li>" + esc(v.titolo || "—") + (dt ? ' <span class="qd-sposta-data">· ' + esc(dt) + "</span>" : "") + "</li>";
    }).join("");
    if (d.altre) li += '<li class="qd-sposta-altre">' + esc(T.altre(d.altre)) + "</li>";
    if (k.m && d.misure.fenomeni && d.misure.fenomeni.length)
      li += '<li class="qd-sposta-banco">' + esc(T.banco(d.misure.fenomeni, d.misure.altri || 0)) + "</li>";
    box.innerHTML = prima + '<p class="qd-sposta-t" id="qd-sposta-t">' + esc(T.domanda(k)) + '</p>' +
      (li ? '<ul class="qd-sposta-lista">' + li + "</ul>" : "") +
      '<p class="qd-sposta-nota">' + esc(T.nota(g)) + "</p>" +
      '<div class="qd-sposta-az">' +
        '<button type="button" class="' + esc(opz.classeSi || "btn") + '" id="qd-sposta-si">' + esc(T.si(g)) + "</button>" +
        '<button type="button" class="' + esc(opz.classeNo || "btn btn--ghost") + '" id="qd-sposta-no">' + esc(T.no(g)) + "</button>" +
      "</div>" +
      '<p class="qd-sposta-esito" id="qd-sposta-esito" role="status" aria-live="polite" hidden></p>';
    var si = box.querySelector("#qd-sposta-si"), no = box.querySelector("#qd-sposta-no"), esito = box.querySelector("#qd-sposta-esito");
    function dici(t) { esito.hidden = false; esito.textContent = t; }
    no.addEventListener("click", function () {
      segnaRifiuto(d.account, d.firma);
      box.innerHTML = '<p class="qd-sposta-esito" id="qd-sposta-esito" role="status">' + esc(T.lasciate(g)) + "</p>";
    });
    si.addEventListener("click", function () {
      si.disabled = true; no.disabled = true;
      fetch("/v1/quaderno2/dispositivo/sposta", {
        method: "POST", headers: intestazioni({ "Content-Type": "application/json" }),
        // SOLO i dati dell'anteprima confermata: voci del Quaderno + misure e stato del banco
        body: JSON.stringify({ ids: (d.ids || []).concat(d.ids_banco || []) })
      }).then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { return { status: r.status, j: j }; }); })
        .then(function (res) {
          if (res.status === 200 && res.j.ok) {
            togliRifiuto(d.account);
            var n = (res.j.spostate || 0) + (res.j.spostate_misure || 0) + (res.j.spostati_stati || 0);
            var fatto = '<p class="qd-sposta-esito ok" id="qd-sposta-fatto" role="status">' + esc(T.fatto(res.j)) + "</p>";
            box.innerHTML = fatto;
            if (typeof opz.dopo === "function") opz.dopo(n);
            // dati anonimi nati DOPO l'anteprima: non spostati; la domanda si rifà solo per loro
            if (res.j.restanti > 0) ricarica(box, opz, fatto);
          } else if (res.status === 409 && res.j.codice === "voci_non_valide") {
            ricarica(box, opz, "", T.cambiate(g));
          } else if (res.status === 409 && res.j.codice === "riprova") {
            ricarica(box, opz, "", T.riprova());
          } else { si.disabled = false; no.disabled = false; dici(T.errore(g)); }
        })
        .catch(function () { si.disabled = false; no.disabled = false; dici(T.errore(g)); });
    });
  }

  window.MatterQuadernoSposta = { monta: monta };
})();
