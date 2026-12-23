/* QUADERNO-SPOSTA — voci del Quaderno scritte SENZA accesso su questo telefono → account, solo con il sì.
   Revisore 23/12 (PR #835 giro 2): su un telefono condiviso quelle voci possono essere di un'altra
   persona, quindi non passano mai da sole all'account di chi accede. Usato da /account e /quaderno.
     MatterQuadernoSposta.monta(contenitore, {sempre:bool, dopo:function(spostate){}, classeSi, classeNo})
   - chiede al server quante voci anonime ha questo telefono (GET /v1/quaderno2/dispositivo);
   - se ce ne sono, mostra il riquadro con le prime voci e due pulsanti:
       «Sì, sono mie: spostale» → POST /v1/quaderno2/dispositivo/sposta (token nell'intestazione);
       «No, lasciale su questo telefono» → ricordato qui (localStorage), per questo account e
         questo insieme di voci: la domanda non torna a ogni pagina;
   - sempre:true (pagina Account): dopo un «no» resta una riga con il pulsante per spostarle dopo.
   Non crea un device_id: se il telefono non ne ha uno, non ha voci anonime. */
(function () {
  "use strict";
  var K_NO = "matter_qd_sposta_no";   // {"<id account>": "<firma delle voci rifiutate>"}
  // firma = impronta dell'insieme di id (dal server): serve SOLO a ricordare il «no» e a rifare la
  // domanda se compaiono voci nuove. Il «sì» manda gli id esatti dell'anteprima (revisore, giro 3).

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

  var T = {
    domanda: function (n) { return n === 1
      ? L({ it: "Su questo telefono c'è 1 voce del Quaderno scritta senza accesso. Vuoi spostarla sul tuo account?",
            en: "This phone has 1 Notebook entry written without signing in. Do you want to move it to your account?",
            es: "En este teléfono hay 1 entrada del Cuaderno escrita sin iniciar sesión. ¿Quieres pasarla a tu cuenta?" })
      : L({ it: "Su questo telefono ci sono " + n + " voci del Quaderno scritte senza accesso. Vuoi spostarle sul tuo account?",
            en: "This phone has " + n + " Notebook entries written without signing in. Do you want to move them to your account?",
            es: "En este teléfono hay " + n + " entradas del Cuaderno escritas sin iniciar sesión. ¿Quieres pasarlas a tu cuenta?" }); },
    nota: function () { return L({ it: "Se il telefono è condiviso, potrebbero essere di un'altra persona: spostale solo se sono tue.",
                                   en: "If the phone is shared, they may belong to someone else: move them only if they are yours.",
                                   es: "Si el teléfono es compartido, podrían ser de otra persona: pásalas solo si son tuyas." }); },
    altre: function (k) { return L({ it: "e altre " + k, en: "and " + k + " more", es: "y " + k + " más" }); },
    si: function () { return L({ it: "Sì, sono mie: spostale", en: "Yes, they're mine: move them", es: "Sí, son mías: pásalas" }); },
    no: function () { return L({ it: "No, lasciale su questo telefono", en: "No, leave them on this phone", es: "No, déjalas en este teléfono" }); },
    fatto: function (n) { return n === 1
      ? L({ it: "Fatto: 1 voce spostata sul tuo account.", en: "Done: 1 entry moved to your account.", es: "Hecho: 1 entrada pasada a tu cuenta." })
      : L({ it: "Fatto: " + n + " voci spostate sul tuo account.", en: "Done: " + n + " entries moved to your account.", es: "Hecho: " + n + " entradas pasadas a tu cuenta." }); },
    lasciate: function () { return L({ it: "Restano su questo telefono, senza account. Puoi spostarle quando vuoi dalla pagina Account.",
                                       en: "They stay on this phone, without an account. You can move them any time from the Account page.",
                                       es: "Se quedan en este teléfono, sin cuenta. Puedes pasarlas cuando quieras desde la página Cuenta." }); },
    restano: function (n) { return n === 1
      ? L({ it: "Su questo telefono resta 1 voce del Quaderno scritta senza accesso.", en: "1 Notebook entry written without signing in remains on this phone.", es: "En este teléfono queda 1 entrada del Cuaderno escrita sin iniciar sesión." })
      : L({ it: "Su questo telefono restano " + n + " voci del Quaderno scritte senza accesso.", en: n + " Notebook entries written without signing in remain on this phone.", es: "En este teléfono quedan " + n + " entradas del Cuaderno escritas sin iniciar sesión." }); },
    sposta_dopo: function () { return L({ it: "Spostale sul mio account", en: "Move them to my account", es: "Pásalas a mi cuenta" }); },
    cambiate: function () { return L({ it: "Le voci di questo telefono sono cambiate: non ho spostato niente. Controlla di nuovo.", en: "This phone's entries have changed: nothing was moved. Check again.", es: "Las entradas de este teléfono han cambiado: no he pasado nada. Compruébalo de nuevo." }); },
    errore: function () { return L({ it: "Non sono riuscito a spostarle: restano su questo telefono. Riprova.", en: "I couldn't move them: they stay on this phone. Try again.", es: "No he podido pasarlas: se quedan en este teléfono. Inténtalo de nuevo." }); }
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
    if (!d.n) { if (prima) { box.hidden = false; box.innerHTML = prima; } else box.hidden = true; return; }
    var rifiutata = rifiuti()[d.account] === d.firma;
    if (rifiutata && !opz.sempre) { box.hidden = true; return; }
    box.hidden = false;
    box.className = (box.className.replace(/\bqd-sposta\b/, "") + " qd-sposta").trim();
    if (rifiutata) {
      box.innerHTML = prima + '<p class="qd-sposta-t" id="qd-sposta-t">' + esc(T.restano(d.n)) + '</p>' +
        '<div class="qd-sposta-az"><button type="button" class="' + esc(opz.classeNo || "btn btn--ghost") + '" id="qd-sposta-dopo">' + esc(T.sposta_dopo()) + '</button></div>';
      box.querySelector("#qd-sposta-dopo").addEventListener("click", function () { togliRifiuto(d.account); disegna(box, d, opz); });
      return;
    }
    var li = (d.voci || []).map(function (v) {
      var dt = data(v.data);
      return "<li>" + esc(v.titolo || "—") + (dt ? ' <span class="qd-sposta-data">· ' + esc(dt) + "</span>" : "") + "</li>";
    }).join("");
    if (d.altre) li += '<li class="qd-sposta-altre">' + esc(T.altre(d.altre)) + "</li>";
    box.innerHTML = prima + '<p class="qd-sposta-t" id="qd-sposta-t">' + esc(T.domanda(d.n)) + '</p>' +
      (li ? '<ul class="qd-sposta-lista">' + li + "</ul>" : "") +
      '<p class="qd-sposta-nota">' + esc(T.nota()) + "</p>" +
      '<div class="qd-sposta-az">' +
        '<button type="button" class="' + esc(opz.classeSi || "btn") + '" id="qd-sposta-si">' + esc(T.si()) + "</button>" +
        '<button type="button" class="' + esc(opz.classeNo || "btn btn--ghost") + '" id="qd-sposta-no">' + esc(T.no()) + "</button>" +
      "</div>" +
      '<p class="qd-sposta-esito" id="qd-sposta-esito" role="status" aria-live="polite" hidden></p>';
    var si = box.querySelector("#qd-sposta-si"), no = box.querySelector("#qd-sposta-no"), esito = box.querySelector("#qd-sposta-esito");
    function dici(t) { esito.hidden = false; esito.textContent = t; }
    no.addEventListener("click", function () {
      segnaRifiuto(d.account, d.firma);
      box.innerHTML = '<p class="qd-sposta-esito" id="qd-sposta-esito" role="status">' + esc(T.lasciate()) + "</p>";
    });
    si.addEventListener("click", function () {
      si.disabled = true; no.disabled = true;
      fetch("/v1/quaderno2/dispositivo/sposta", {
        method: "POST", headers: intestazioni({ "Content-Type": "application/json" }),
        body: JSON.stringify({ ids: d.ids || [] })   // SOLO le voci dell'anteprima confermata
      }).then(function (r) { return r.json().catch(function () { return {}; }).then(function (j) { return { status: r.status, j: j }; }); })
        .then(function (res) {
          if (res.status === 200 && res.j.ok) {
            togliRifiuto(d.account);
            var fatto = '<p class="qd-sposta-esito ok" id="qd-sposta-fatto" role="status">' + esc(T.fatto(res.j.spostate || 0)) + "</p>";
            box.innerHTML = fatto;
            if (typeof opz.dopo === "function") opz.dopo(res.j.spostate || 0);
            // voci anonime nate DOPO l'anteprima: non spostate; la domanda si rifà solo per loro
            if (res.j.restanti > 0) ricarica(box, opz, fatto);
          } else if (res.status === 409 && res.j.codice === "voci_non_valide") {
            ricarica(box, opz, "", T.cambiate());
          } else { si.disabled = false; no.disabled = false; dici(T.errore()); }
        })
        .catch(function () { si.disabled = false; no.disabled = false; dici(T.errore()); });
    });
  }

  window.MatterQuadernoSposta = { monta: monta };
})();
