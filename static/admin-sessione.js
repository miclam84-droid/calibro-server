/* admin-sessione.js — chiamate delle pagine admin con la sessione del browser (criterio C7).
   La chiave admin NON sta più nell'indirizzo né nella pagina: il browser manda da solo il cookie
   di sessione (ottenuto da /admin/accesso). Per le richieste che cambiano dati serve anche il
   token CSRF, letto dal cookie matter_admin_csrf e rimandato nell'header X-CSRF-Token. */
(function () {
  "use strict";
  function adminCsrf() {
    var m = document.cookie.match(/(?:^|;\s*)matter_admin_csrf=([^;]*)/);
    return m ? decodeURIComponent(m[1]) : "";
  }
  function adminAccesso() {
    location.href = "/admin/accesso?prossima=" + encodeURIComponent(location.pathname + location.search);
  }
  function adminFetch(url, opzioni) {
    var o = opzioni || {};
    var metodo = (o.method || "GET").toUpperCase();
    var h = new Headers(o.headers || {});
    if (metodo !== "GET" && metodo !== "HEAD") h.set("X-CSRF-Token", adminCsrf());
    o.headers = h;
    o.credentials = "same-origin";
    return fetch(url, o);
  }
  window.adminCsrf = adminCsrf;
  window.adminAccesso = adminAccesso;
  window.adminFetch = adminFetch;
})();
