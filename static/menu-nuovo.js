/* ============================================================================
   menu-nuovo.js — CREATORE DI CARTE (Matter Bench)
   ----------------------------------------------------------------------------
   Due anime:
     1) VOCE LIBERA — l'utente scrive QUALSIASI voce (nome, prezzo, descrizione,
        sezione). Una pizza, un vino, un cocktail non sono preparazioni
        scientifiche: vanno scritti a mano.
     2) PREPARAZIONE PROFILATA — quando una voce E' una preparazione salvata
        (funzione="composer" nel Quaderno), la si aggancia. Tocco scientifico:
        gli ingredienti profilati arricchiscono la voce (allergeni dedotti).
   Poi un passo DESIGN & ESPORT: tipo carta, template, colore, logo, footer,
   anteprima HTML e PDF scaricabile (il deliverable).

   Backend: /v1/menu/crea · /v1/menu/<mid>/salva ·
   /v1/menu/upload-logo · /v1/menu/<mid>/render · /v1/menu/<mid>/pdf.
   Design congelato: solo i token di matter3.css. i18n it/en/es via _L().
   Anonimo: X-Device-Id da localStorage 'matter_device_id'; loggato: anche X-Token
   (G1: crea/salva/pdf/upload-logo riconoscono il proprietario del menu).
   ========================================================================== */
(function () {
  "use strict";

  /* ─── identita' dispositivo (stesso pattern delle altre pagine nuove) ─── */
  function devId() {
    try {
      var d = localStorage.getItem("matter_device_id");   // mai il token di sessione (revisore 19/12)
      if (!d) {
        d = (window.crypto && crypto.randomUUID)
          ? crypto.randomUUID()
          : "xxxxxxxx-xxxx-4xxx-yxxx-xxxxxxxxxxxx".replace(/[xy]/g, function (c) {
              var r = Math.random() * 16 | 0, v = c === "x" ? r : (r & 0x3 | 0x8);
              return v.toString(16);
            });
        localStorage.setItem("matter_device_id", d);
      }
      return d;
    } catch (e) { return "anon"; }
  }
  /* G1: le rotte dei menu riconoscono il proprietario da X-Token (utente loggato)
     o, in mancanza, da X-Device-Id. Header comuni alle chiamate sui menu. */
  function hdrId(extra) {
    var h = extra || {};
    h["X-Device-Id"] = devId();
    try { var tk = localStorage.getItem("matter_token"); if (tk) h["X-Token"] = tk; } catch (e) {}
    return h;
  }
  /* Quaderno sull'account (PR quaderno-account): le preparazioni salvate (lista, dettaglio) e il
     food cost col TUO listino si leggono con la stessa identità del Quaderno: X-Device-Id sempre,
     X-Token se hai fatto l'accesso. Senza token, da collegato, la lista resterebbe vuota e il
     food cost perderebbe i tuoi prezzi (spostati sull'account all'accesso). */
  function hdrQuaderno(extra) {
    var h = hdrId(extra);
    h["Accept"] = h["Accept"] || "application/json";
    return h;
  }
  /* G1: se il token salvato non vale più (scaduto), le rotte dei menu rispondono 401
     {codice:"sessione_scaduta"} e NON ripiegano sul dispositivo. Qui si spiega e si
     rimanda al login già esistente (pagina /account) in una nuova scheda, cosi' la carta
     in costruzione resta aperta. Al clic si toglie il token scaduto (come fa "Esci"),
     cosi' /account mostra subito il modulo di accesso. */
  function sessioneScaduta(status, d) { return status === 401 && !!d && d.codice === "sessione_scaduta"; }
  function htmlSessioneScaduta() {
    return L({ it: "La sessione è scaduta: ", en: "Your session has expired: ", es: "La sesión ha caducado: " }) +
      '<a href="/account" target="_blank" rel="noopener" data-rifai-accesso="1">' +
      L({ it: "rifai l'accesso", en: "sign in again", es: "vuelve a iniciar sesión" }) + "</a> " +
      L({ it: "(si apre in una nuova scheda), poi torna qui e riprova. La carta resta qui.",
          en: "(opens in a new tab), then come back and try again. Your menu stays here.",
          es: "(se abre en una pestaña nueva), luego vuelve aquí e inténtalo de nuevo. La carta se queda aquí." });
  }
  document.addEventListener("click", function (e) {
    var a = e.target && e.target.closest ? e.target.closest("a[data-rifai-accesso]") : null;
    if (!a) return;
    try { localStorage.removeItem("matter_token"); localStorage.removeItem("matter_piano"); localStorage.removeItem("matter_email"); } catch (er) {}
  });

  function L(o) { return (window._L ? window._L(o) : (o && (o.it || ""))); }
  function esc(s) {
    return String(s == null ? "" : s).replace(/[&<>"']/g, function (c) {
      return { "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" }[c];
    });
  }
  function cap(s) { s = String(s || ""); return s ? s.charAt(0).toUpperCase() + s.slice(1) : s; }
  function dataOggi() {
    var dt = new Date(), z = function (n) { return (n < 10 ? "0" : "") + n; };
    return dt.getFullYear() + "-" + z(dt.getMonth() + 1) + "-" + z(dt.getDate());
  }
  function lang() { return window._lang || "it"; }

  /* ─── stato ─── */
  var voci = [];            // [{uid, tipo:'libera'|'profilata', nome, prezzo, descrizione, sezione, ricetta_id?, ingredienti?, prep_id?}]
  var disponibili = [];     // [{id, titolo, creato}]
  var _uidSeq = 0;
  var editUid = null;       // uid della voce in modifica in-place (null = nessuna)
  var stato = {
    tipoUI: "food",         // food | pizze | drink | vini
    mid: null,              // id del menu salvato
    tipoSalvato: null       // tipo_menu con cui il menu e' stato creato (per decidere crea vs salva)
  };
  var design = {
    template: "essenziale",
    accent: "",             // hex con # (vuoto = usa quello del template)
    variante: "chiaro",     // chiaro | scuro (token tema del locale)
    logoUrl: "",
    footer: "",
    font: "auto"            // auto | serif | sans
  };

  /* tipo UI -> tipo_menu del backend (pizze->food, food->food, drink->drink, vini->wine) */
  function tipoMenu() {
    return { food: "food", pizze: "food", drink: "drink", vini: "wine" }[stato.tipoUI] || "food";
  }

  /* ─── riferimenti DOM ─── */
  var segTipo, inpNome, inpLocale,
      lbNome, lbPrezzo, lbDesc, lbSez, btnAddLibera,
      dispStato, dispBox, dispToggle, dispWrap,
      vuoto, lista, btnSalva, salvaEsito,
      design3, dsTemplate, dsAccent, dsVariante, dsFooter, dsFont, dsLogoInput, dsLogoStato, dsLogoPrev,
      previewFrame, btnAnteprima, btnPdf, linkRender;

  function $(id) { return document.getElementById(id); }

  /* ─── SELETTORE TIPO CARTA ─── */
  function renderSegTipo() {
    if (!segTipo) return;
    var tipi = [
      { k: "food", lab: { it: "Food", en: "Food", es: "Food" } },
      { k: "pizze", lab: { it: "Pizze", en: "Pizzas", es: "Pizzas" } },
      { k: "drink", lab: { it: "Drink", en: "Drinks", es: "Tragos" } },
      { k: "vini", lab: { it: "Vini", en: "Wines", es: "Vinos" } }
    ];
    segTipo.innerHTML = "";
    tipi.forEach(function (t) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "seg-b" + (stato.tipoUI === t.k ? " is-on" : "");
      b.textContent = L(t.lab);
      b.setAttribute("aria-pressed", stato.tipoUI === t.k ? "true" : "false");
      b.addEventListener("click", function () {
        if (stato.tipoUI === t.k) return;
        stato.tipoUI = t.k;
        renderSegTipo();
        aggiornaSuggerimentoSezione();
      });
      segTipo.appendChild(b);
    });
  }

  /* suggerimento di sezione contestuale al tipo (solo placeholder, non vincola) */
  function aggiornaSuggerimentoSezione() {
    var ph = {
      food: { it: "es. Antipasti, Primi, Dolci", en: "e.g. Starters, Mains, Desserts", es: "p.ej. Entrantes, Principales, Postres" },
      pizze: { it: "es. Classiche, Speciali, Bianche", en: "e.g. Classic, Special, White", es: "p.ej. Clásicas, Especiales, Blancas" },
      drink: { it: "es. Signature, Classici, Analcolici", en: "e.g. Signature, Classics, Alcohol-free", es: "p.ej. Signature, Clásicos, Sin alcohol" },
      vini: { it: "es. lascia vuoto: li ordina da sé", en: "e.g. leave blank: auto-sorted", es: "p.ej. déjalo vacío: se ordena solo" }
    }[stato.tipoUI];
    var inp = $("vl-sezione");
    if (inp) inp.setAttribute("placeholder", L(ph));
  }

  /* ─── VOCE LIBERA: aggiungi ─── */
  function aggiungiLibera() {
    var nome = ($("vl-nome").value || "").trim();
    var errBox = $("vl-err");
    if (!nome) {
      errBox.hidden = false;
      errBox.textContent = L({ it: "Il nome della voce è obbligatorio.", en: "The item name is required.", es: "El nombre del elemento es obligatorio." });
      $("vl-nome").focus();
      return;
    }
    errBox.hidden = true;
    voci.push({
      uid: ++_uidSeq,
      tipo: "libera",
      nome: nome,
      prezzo: ($("vl-prezzo").value || "").trim(),
      descrizione: ($("vl-desc").value || "").trim(),
      sezione: ($("vl-sezione").value || "").trim()
    });
    // pulisco nome/prezzo/descrizione, lascio la sezione (si aggiungono piu' voci nella stessa)
    $("vl-nome").value = "";
    $("vl-prezzo").value = "";
    $("vl-desc").value = "";
    $("vl-nome").focus();
    renderVoci();
    invalidaSalvataggio();
  }

  /* ─── PREPARAZIONE PROFILATA: aggiungi (con arricchimento best-effort) ─── */
  function giaProfilata(prepId) {
    return voci.some(function (v) { return v.tipo === "profilata" && v.prep_id === prepId; });
  }
  function aggiungiProfilata(p, btn) {
    if (giaProfilata(p.id)) return;
    if (btn) { btn.disabled = true; btn.textContent = L({ it: "aggiungo…", en: "adding…", es: "añadiendo…" }); }
    // best-effort: leggo i componenti della preparazione per dedurre gli allergeni lato backend
    fetch("/v1/quaderno2/" + encodeURIComponent(p.id), {
      headers: hdrQuaderno()
    })
      .then(function (r) { return r.ok ? r.json() : null; })
      .catch(function () { return null; })
      .then(function (d) {
        var ingr = [];
        try {
          var si = d && d.record && d.record.stato_input;
          var comp = si && (si.componenti || si.ingredienti);
          if (Array.isArray(comp)) {
            // tengo le GRAMMATURE se ci sono (servono al food cost); accetto stringa o oggetto
            ingr = comp.map(function (c) {
              if (typeof c === "string") return { nome: c };
              if (c && typeof c === "object") return { nome: c.nome || "", quantita: c.quantita || c["quantità"] || c.qta || "", unita: c.unita || c["unità"] || "" };
              return null;
            }).filter(function (x) { return x && x.nome; });
          }
        } catch (e) { ingr = []; }
        voci.push({
          uid: ++_uidSeq,
          tipo: "profilata",
          nome: cap(p.titolo),
          prezzo: "",
          descrizione: "",
          sezione: "",
          ricetta_id: p.id,
          ingredienti: ingr,
          prep_id: p.id
        });
        renderVoci();
        renderDisp();
        invalidaSalvataggio();
      });
  }

  /* ─── RENDER: preparazioni profilate disponibili ─── */
  function renderDisp() {
    if (!dispBox) return;
    dispBox.innerHTML = "";
    disponibili.forEach(function (p) {
      var li = document.createElement("li");
      li.className = "prep";
      var corpo = document.createElement("div");
      corpo.className = "prep-corpo";
      var nome = document.createElement("div");
      nome.className = "prep-nome";
      nome.textContent = cap(p.titolo);
      corpo.appendChild(nome);
      var meta = document.createElement("span");
      meta.className = "prep-meta";
      meta.textContent = L({ it: "preparazione profilata", en: "profiled preparation", es: "preparación perfilada" }) + (p.creato ? " · " + p.creato : "");
      corpo.appendChild(meta);
      li.appendChild(corpo);

      var add = document.createElement("button");
      add.type = "button";
      add.className = "prep-add";
      var dentro = giaProfilata(p.id);
      add.textContent = dentro ? L({ it: "nel menu ✓", en: "in the menu ✓", es: "en el menú ✓" }) : L({ it: "+ nel menu", en: "+ to menu", es: "+ al menú" });
      add.disabled = dentro;
      add.setAttribute("aria-label", (dentro ? L({ it: "Già nel menu: ", en: "Already in the menu: ", es: "Ya en el menú: " }) : L({ it: "Aggiungi al menu: ", en: "Add to the menu: ", es: "Añadir al menú: " })) + cap(p.titolo));
      add.addEventListener("click", function () { aggiungiProfilata(p, add); });
      li.appendChild(add);
      dispBox.appendChild(li);
    });
  }

  /* ─── RENDER: lista voci del menu (riordinabili / eliminabili) ─── */
  function renderVoci() {
    if (!lista) return;
    lista.innerHTML = "";
    if (!voci.length) {
      vuoto.hidden = false; lista.hidden = true;
      btnSalva.disabled = true;
      return;
    }
    vuoto.hidden = true; lista.hidden = false;
    btnSalva.disabled = false;

    voci.forEach(function (v, idx) {
      // voce in modifica in-place: mostro il form precompilato al posto della riga
      if (editUid === v.uid) {
        lista.appendChild(formModifica(v, idx));
        return;
      }

      var li = document.createElement("li");
      li.className = "voce";

      var corpo = document.createElement("div");
      corpo.className = "voce-corpo";

      var riga = document.createElement("div");
      riga.className = "voce-riga";
      var nome = document.createElement("span");
      nome.className = "voce-nome";
      nome.textContent = v.nome;
      riga.appendChild(nome);
      if (v.prezzo) {
        var pr = document.createElement("span");
        pr.className = "voce-prezzo num";
        pr.textContent = v.prezzo;
        riga.appendChild(pr);
      }
      corpo.appendChild(riga);

      // meta: sezione + tipo (libera / profilata)
      var meta = document.createElement("div");
      meta.className = "voce-meta";
      var parti = [];
      if (v.sezione) parti.push(esc(v.sezione));
      if (v.tipo === "profilata") {
        parti.push('<span class="tag-prof">' + L({ it: "profilata", en: "profiled", es: "perfilada" }) + "</span>");
      }
      if (v.descrizione) parti.push('<span class="voce-desc">' + esc(v.descrizione) + "</span>");
      if (parti.length) { meta.innerHTML = parti.join(' <span class="sep">·</span> '); corpo.appendChild(meta); }

      li.appendChild(corpo);

      // controlli: modifica / su / giu / elimina
      var ctrl = document.createElement("div");
      ctrl.className = "voce-ctrl";
      var ed = document.createElement("button");
      ed.type = "button"; ed.className = "voce-mv"; ed.textContent = "✎";
      ed.setAttribute("aria-label", L({ it: "Modifica", en: "Edit", es: "Editar" }) + ": " + v.nome);
      ed.addEventListener("click", function () { apriModifica(v.uid); });
      ctrl.appendChild(ed);
      var up = document.createElement("button");
      up.type = "button"; up.className = "voce-mv"; up.textContent = "↑";
      up.disabled = idx === 0;
      up.setAttribute("aria-label", L({ it: "Sposta su", en: "Move up", es: "Subir" }) + ": " + v.nome);
      up.addEventListener("click", function () { muovi(idx, -1); });
      var dn = document.createElement("button");
      dn.type = "button"; dn.className = "voce-mv"; dn.textContent = "↓";
      dn.disabled = idx === voci.length - 1;
      dn.setAttribute("aria-label", L({ it: "Sposta giù", en: "Move down", es: "Bajar" }) + ": " + v.nome);
      dn.addEventListener("click", function () { muovi(idx, 1); });
      var x = document.createElement("button");
      x.type = "button"; x.className = "voce-x"; x.textContent = "✕";
      x.setAttribute("aria-label", L({ it: "Togli dal menu", en: "Remove from menu", es: "Quitar del menú" }) + ": " + v.nome);
      x.addEventListener("click", function () {
        voci.splice(idx, 1);
        renderVoci(); renderDisp(); invalidaSalvataggio();
      });
      ctrl.appendChild(up); ctrl.appendChild(dn); ctrl.appendChild(x);
      li.appendChild(ctrl);

      lista.appendChild(li);
    });
  }
  function muovi(idx, dir) {
    var j = idx + dir;
    if (j < 0 || j >= voci.length) return;
    var t = voci[idx]; voci[idx] = voci[j]; voci[j] = t;
    renderVoci(); invalidaSalvataggio();
  }

  /* ─── MODIFICA IN-PLACE di una voce già nella carta ───
     Riusa i campi e le validazioni del form di aggiunta (nome obbligatorio;
     sezione/prezzo/descrizione facoltativi). Per una voce PROFILATA cambia solo
     il testo visibile: uid, tipo, ricetta_id, ingredienti e prep_id restano
     intatti, così l'aggancio scientifico e gli allergeni dedotti non si perdono. */
  function campoText(id, etichetta, valore, maxlen) {
    var lab = document.createElement("label");
    lab.className = "campo"; lab.setAttribute("for", id);
    var sp = document.createElement("span"); sp.textContent = etichetta; lab.appendChild(sp);
    var inp = document.createElement("input");
    inp.type = "text"; inp.id = id; inp.maxLength = maxlen;
    inp.setAttribute("autocomplete", "off");
    inp.value = valore || "";
    lab.appendChild(inp);
    return lab;
  }
  function campoArea(id, etichetta, valore, maxlen) {
    var lab = document.createElement("label");
    lab.className = "campo"; lab.setAttribute("for", id);
    var sp = document.createElement("span"); sp.textContent = etichetta; lab.appendChild(sp);
    var ta = document.createElement("textarea");
    ta.id = id; ta.maxLength = maxlen;
    ta.value = valore || "";
    lab.appendChild(ta);
    return lab;
  }
  function apriModifica(uid) {
    editUid = uid;
    renderVoci();
    var f = $("vm-nome-" + uid);
    if (f) { try { f.focus(); var n = f.value.length; f.setSelectionRange(n, n); } catch (e) {} }
  }
  function annullaModifica() {
    editUid = null;
    renderVoci();
  }
  function salvaModifica(v) {
    var campoNome = $("vm-nome-" + v.uid);
    if (!campoNome) { editUid = null; renderVoci(); return; }
    var nome = (campoNome.value || "").trim();
    var errBox = $("vm-err-" + v.uid);
    if (!nome) {
      if (errBox) {
        errBox.hidden = false;
        errBox.textContent = L({ it: "Il nome della voce è obbligatorio.", en: "The item name is required.", es: "El nombre del elemento es obligatorio." });
      }
      try { campoNome.focus(); } catch (e) {}
      return;
    }
    // aggiorno SOLO il testo visibile; conservo gli altri campi (incl. ricetta_id/ingredienti/prep_id)
    v.nome = nome;
    v.prezzo = (($("vm-prezzo-" + v.uid) || {}).value || "").trim();
    v.descrizione = (($("vm-desc-" + v.uid) || {}).value || "").trim();
    v.sezione = (($("vm-sezione-" + v.uid) || {}).value || "").trim();
    editUid = null;
    renderVoci();
    invalidaSalvataggio();
  }
  function formModifica(v) {
    var li = document.createElement("li");
    li.className = "voce voce-edit";

    var box = document.createElement("div");
    box.className = "voce-corpo";
    box.style.width = "100%";

    var nomeLab = campoText("vm-nome-" + v.uid, L({ it: "Nome *", en: "Name *", es: "Nombre *" }), v.nome, 160);
    box.appendChild(nomeLab);
    var nomeInp = nomeLab.querySelector("input");
    if (nomeInp) {
      nomeInp.addEventListener("keydown", function (e) {
        if (e.key === "Enter") { e.preventDefault(); salvaModifica(v); }
        else if (e.key === "Escape") { e.preventDefault(); annullaModifica(); }
      });
    }

    var due = document.createElement("div");
    due.className = "libera-due";
    due.appendChild(campoText("vm-sezione-" + v.uid, L({ it: "Sezione", en: "Section", es: "Sección" }), v.sezione, 80));
    due.appendChild(campoText("vm-prezzo-" + v.uid, L({ it: "Prezzo", en: "Price", es: "Precio" }), v.prezzo, 24));
    box.appendChild(due);

    box.appendChild(campoArea("vm-desc-" + v.uid, L({ it: "Descrizione", en: "Description", es: "Descripción" }), v.descrizione, 500));

    // promemoria: per le voci profilate l'aggancio scientifico resta collegato
    if (v.tipo === "profilata") {
      var nota = document.createElement("p");
      nota.className = "voce-meta";
      nota.style.margin = "2px 0 10px";
      nota.innerHTML = '<span class="tag-prof">' + L({ it: "profilata", en: "profiled", es: "perfilada" }) + "</span> " +
        esc(L({ it: "l'aggancio alla preparazione e gli allergeni restano collegati.", en: "the link to the preparation and its allergens stay connected.", es: "el vínculo con la preparación y sus alérgenos se mantienen." }));
      box.appendChild(nota);
    }

    var err = document.createElement("div");
    err.className = "libera-err";
    err.id = "vm-err-" + v.uid;
    err.hidden = true;
    box.appendChild(err);

    var az = document.createElement("div");
    az.style.display = "flex"; az.style.gap = "10px"; az.style.flexWrap = "wrap";
    var bSalva = document.createElement("button");
    bSalva.type = "button"; bSalva.className = "btn"; bSalva.style.flex = "1 1 auto";
    bSalva.textContent = L({ it: "Salva modifica", en: "Save change", es: "Guardar cambio" });
    bSalva.addEventListener("click", function () { salvaModifica(v); });
    var bAnnulla = document.createElement("button");
    bAnnulla.type = "button"; bAnnulla.className = "btn btn--ghost"; bAnnulla.style.flex = "1 1 auto";
    bAnnulla.textContent = L({ it: "Annulla", en: "Cancel", es: "Cancelar" });
    bAnnulla.addEventListener("click", annullaModifica);
    az.appendChild(bSalva); az.appendChild(bAnnulla);
    box.appendChild(az);

    li.appendChild(box);
    return li;
  }

  /* se cambio il menu dopo averlo salvato, nascondo il passo esport finché non ri-salvo */
  function invalidaSalvataggio() {
    if (stato.mid && design3) {
      design3.classList.add("is-stale");
    }
    // le conferme mostrate valgono per la carta salvata: dopo una modifica si risalva
    if (confAll && !confAll.hidden) {
      confAll.classList.add("is-stale");
      var av = confAll.querySelector(".conf-stale");
      if (av) av.hidden = false;
    }
  }

  /* ─── CONFERMA DEGLI ALLERGENI (PR onesta-utente, audit FE-02/FE-03) ───
     Gli allergeni e i bollini dedotti dall'app sono proposte. La carta pubblica li mostra come
     dichiarati solo dopo che il ristoratore ha confermato quel piatto (D.Lgs 231/2017 art. 19:
     la responsabilità dell'informazione è dell'operatore). Qui, piatto per piatto: allergeni
     certi, possibili (da verificare), avvertenze, bollini proposti e il pulsante «Confermo». */
  var confAll = null;
  var NOMI_DIETA = {
    vegano: { it: "vegano", en: "vegan", es: "vegano" },
    vegetariano: { it: "vegetariano", en: "vegetarian", es: "vegetariano" },
    senza_glutine: { it: "senza glutine", en: "gluten-free", es: "sin gluten" },
    senza_lattosio: { it: "senza lattosio", en: "lactose-free", es: "sin lactosa" }
  };
  function dataBreve(iso) {
    try { var d = new Date(iso); if (!isNaN(d.getTime())) return d.toLocaleString(lang() === "en" ? "en-GB" : (lang() === "es" ? "es-ES" : "it-IT"), { day: "2-digit", month: "2-digit", year: "numeric", hour: "2-digit", minute: "2-digit" }); } catch (e) {}
    return String(iso || "");
  }
  function rigaConf(etichetta, testo, classe) {
    var p = document.createElement("p");
    p.className = "conf-riga" + (classe ? " " + classe : "");
    var b = document.createElement("span"); b.className = "conf-lab"; b.textContent = etichetta;
    p.appendChild(b);
    p.appendChild(document.createTextNode(" " + testo));
    return p;
  }
  function renderConferme(voci) {
    if (!confAll) return;
    confAll.classList.remove("is-stale");
    confAll.innerHTML = "";
    if (!Array.isArray(voci) || !voci.length) { confAll.hidden = true; return; }
    var h = document.createElement("h3"); h.className = "conf-tit";
    h.textContent = L({ it: "Allergeni da confermare", en: "Allergens to confirm", es: "Alérgenos por confirmar" });
    confAll.appendChild(h);
    var intro = document.createElement("p"); intro.className = "conf-intro";
    intro.textContent = L({
      it: "Questi allergeni li ha dedotti l'app dagli ingredienti: sono proposte, non certezze. L'informazione al cliente è responsabilità tua (D.Lgs 231/2017). Controlla ogni piatto e premi «Confermo»: solo allora la carta pubblica li mostra. Finché non confermi, il cliente legge «allergeni in verifica: chiedere al personale» e nessun bollino dieta.",
      en: "These allergens were deduced by the app from the ingredients: they are proposals, not certainties. The information given to customers is your responsibility (Italian Legislative Decree 231/2017). Check each dish and press «I confirm»: only then does the public menu show them. Until you confirm, customers read «allergens being checked: ask the staff» and no diet labels.",
      es: "Estos alérgenos los ha deducido la app de los ingredientes: son propuestas, no certezas. La información al cliente es responsabilidad tuya (D.Lgs 231/2017). Revisa cada plato y pulsa «Confirmo»: solo entonces la carta pública los muestra. Mientras no confirmes, el cliente lee «alérgenos en verificación: preguntar al personal» y ningún distintivo de dieta."
    });
    confAll.appendChild(intro);
    var stale = document.createElement("p"); stale.className = "conf-stale"; stale.hidden = true;
    stale.textContent = L({ it: "Hai modificato la carta: salvala di nuovo prima di confermare.", en: "You changed the menu: save it again before confirming.", es: "Has modificado la carta: guárdala de nuevo antes de confirmar." });
    confAll.appendChild(stale);
    var ul = document.createElement("ul"); ul.className = "conf-lista";
    voci.forEach(function (v) {
      var li = document.createElement("li");
      li.className = "conf-voce" + (v.confermata ? " is-ok" : "");
      var top = document.createElement("div"); top.className = "conf-top";
      var nm = document.createElement("span"); nm.className = "conf-nome"; nm.textContent = v.nome || "—";
      var st = document.createElement("span"); st.className = "conf-stato";
      if (v.confermata) { st.className += " ok"; st.textContent = L({ it: "Confermato il ", en: "Confirmed on ", es: "Confirmado el " }) + dataBreve(v.confermata_il); }
      else if (v.confermabile) { st.textContent = L({ it: "Da confermare", en: "To confirm", es: "Por confirmar" }); }
      else { st.className += " no"; st.textContent = L({ it: "Non analizzato", en: "Not analysed", es: "No analizado" }); }
      top.appendChild(nm); top.appendChild(st); li.appendChild(top);
      if (v.confermabile || v.confermata) {
        var certi = (v.certi || []).map(function (a) { return a.nome; });
        li.appendChild(rigaConf(L({ it: "Certi:", en: "Certain:", es: "Seguros:" }),
          certi.length ? certi.join(", ") : L({ it: "nessuno trovato negli ingredienti scritti (non è una garanzia di assenza)", en: "none found in the ingredients written (not a guarantee of absence)", es: "ninguno encontrado en los ingredientes escritos (no es una garantía de ausencia)" })));
        if ((v.possibili || []).length) {
          li.appendChild(rigaConf(L({ it: "Possibili, da verificare:", en: "Possible, to be checked:", es: "Posibles, por verificar:" }),
            v.possibili.map(function (p) { return p.nome + (p.motivo ? " (" + p.motivo + ")" : ""); }).join("; "), "poss"));
        }
        if (v.avvertenza) li.appendChild(rigaConf(L({ it: "Attenzione:", en: "Note:", es: "Atención:" }), v.avvertenza, "poss"));
        var bol = Object.keys(NOMI_DIETA).filter(function (k) { return v.dieta && v.dieta[k]; })
          .filter(function (k) { return !(k === "vegetariano" && v.dieta.vegano); })
          .map(function (k) { return L(NOMI_DIETA[k]); });
        li.appendChild(rigaConf(L({ it: "Bollini proposti:", en: "Proposed labels:", es: "Distintivos propuestos:" }),
          bol.length ? bol.join(" · ") : L({ it: "nessuno", en: "none", es: "ninguno" })));
        if (v.fonte === "ristoratore") li.appendChild(rigaConf(L({ it: "Fonte:", en: "Source:", es: "Fuente:" }), L({ it: "allergeni scritti a mano da te", en: "allergens entered by hand by you", es: "alérgenos escritos a mano por ti" })));
        var b = document.createElement("button");
        b.type = "button";
        b.className = "btn btn--block conf-btn" + (v.confermata ? " btn--ghost" : "");
        b.textContent = v.confermata
          ? L({ it: "Ritira la conferma", en: "Withdraw confirmation", es: "Retirar la confirmación" })
          : L({ it: "Confermo allergeni e bollini di questo piatto", en: "I confirm this dish's allergens and labels", es: "Confirmo alérgenos y distintivos de este plato" });
        b.setAttribute("data-indice", String(v.indice));
        b.addEventListener("click", function () { inviaConferma(v, !v.confermata, b, li); });
        li.appendChild(b);
      } else {
        li.appendChild(rigaConf("", L({ it: "Non si può confermare: l'app non ha abbastanza dati. Scrivi gli ingredienti (o gli allergeni a mano) e salva di nuovo. Sulla carta il piatto resta segnato «allergeni non analizzati».", en: "It can't be confirmed: the app doesn't have enough data. Add the ingredients (or the allergens by hand) and save again. On the menu the dish stays marked «allergens not analysed».", es: "No se puede confirmar: la app no tiene datos suficientes. Escribe los ingredientes (o los alérgenos a mano) y vuelve a guardar. En la carta el plato sigue marcado «alérgenos no analizados»." }), "no"));
      }
      var err = document.createElement("p"); err.className = "conf-err"; err.hidden = true; err.setAttribute("role", "alert");
      li.appendChild(err);
      ul.appendChild(li);
    });
    confAll.appendChild(ul);
    confAll.hidden = false;
  }
  /* Ciò che il pannello ha MOSTRATO per questo piatto (revisione interna #870, P1): allergeni
     certi, possibili e bollini. Il server lo confronta con lo stato salvato adesso: se nel
     frattempo sono cambiati (altra scheda, altro dispositivo) risponde 409 e non salva nulla. */
  function firmaMostrata(v) {
    var dieta = {};
    Object.keys(NOMI_DIETA).forEach(function (k) { dieta[k] = !!(v.dieta && v.dieta[k]); });
    return {
      allergeni: (v.certi || []).map(function (a) { return a.id; }),
      possibili: (v.possibili || []).map(function (p) { return p.id; }),
      dieta: dieta
    };
  }
  function avvisoConf(testo) {
    if (!confAll) return;
    var p = document.createElement("p");
    p.className = "conf-err conf-err--alto"; p.setAttribute("role", "alert");
    p.textContent = testo;
    var intro = confAll.querySelector(".conf-intro");
    if (intro && intro.nextSibling) confAll.insertBefore(p, intro.nextSibling);
    else confAll.insertBefore(p, confAll.firstChild);
  }
  /* 409: lo stato mostrato non è più quello salvato. Si ricarica dal server e si mostra il nuovo
     stato, con il motivo in alto; la conferma vecchia non è stata salvata. */
  function ricaricaConferme(motivo) {
    var eraStale = confAll.classList.contains("is-stale");
    fetch("/v1/menu/" + encodeURIComponent(stato.mid), { headers: hdrId({ "Accept": "application/json" }) })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { ok: r.ok, body: d }; }); })
      .then(function (res) {
        if (res.ok && res.body && Array.isArray(res.body.allergeni_voci)) {
          renderConferme(res.body.allergeni_voci);
          if (eraStale) invalidaSalvataggio();
          aggiornaAnteprimaSoft();
        }
        avvisoConf(motivo);
      })
      .catch(function () { avvisoConf(motivo); });
  }
  function inviaConferma(v, conferma, btn, li) {
    if (!stato.mid || confAll.classList.contains("is-stale")) {
      var e0 = li.querySelector(".conf-err");
      if (e0) { e0.hidden = false; e0.textContent = L({ it: "Hai modificato la carta: salvala di nuovo prima di confermare.", en: "You changed the menu: save it again before confirming.", es: "Has modificado la carta: guárdala de nuevo antes de confirmar." }); }
      return;
    }
    btn.disabled = true;
    var orig = btn.textContent;
    btn.textContent = L({ it: "Salvo…", en: "Saving…", es: "Guardando…" });
    fetch("/v1/menu/" + encodeURIComponent(stato.mid) + "/allergeni/conferma", {
      method: "POST",
      headers: hdrId({ "Content-Type": "application/json", "Accept": "application/json" }),
      body: JSON.stringify(conferma
        ? { indice: v.indice, impronta: v.impronta, conferma: true, mostrato: firmaMostrata(v), lingua: lang() }
        : { indice: v.indice, impronta: v.impronta, conferma: false, lingua: lang() })
    })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { status: r.status, body: d }; }); })
      .then(function (res) {
        var d = res.body || {};
        if (res.status === 200 && d.ok && Array.isArray(d.allergeni_voci)) {
          // «fatta» solo dopo la risposta del server (UI-5)
          renderConferme(d.allergeni_voci);
          aggiornaAnteprimaSoft();
          return;
        }
        if (res.status === 409) {
          // il piatto o i suoi allergeni sono cambiati: niente salvato, si mostra lo stato nuovo
          ricaricaConferme((d && d.errore) ? String(d.errore) : L({ it: "Il piatto è cambiato: la conferma non è stata salvata. Ricontrolla lo stato aggiornato.", en: "The dish changed: the confirmation was not saved. Check the updated state.", es: "El plato ha cambiado: la confirmación no se ha guardado. Revisa el estado actualizado." }));
          return;
        }
        btn.disabled = false; btn.textContent = orig;
        var e = li.querySelector(".conf-err");
        if (!e) return;
        e.hidden = false;
        if (sessioneScaduta(res.status, d)) e.innerHTML = htmlSessioneScaduta();
        else e.textContent = (d && d.errore) ? String(d.errore) : L({ it: "Conferma non salvata (errore " + res.status + "). Riprova.", en: "Confirmation not saved (error " + res.status + "). Try again.", es: "Confirmación no guardada (error " + res.status + "). Inténtalo de nuevo." });
      })
      .catch(function () {
        btn.disabled = false; btn.textContent = orig;
        var e = li.querySelector(".conf-err");
        if (e) { e.hidden = false; e.textContent = L({ it: "Conferma non salvata: il server non è raggiungibile ora.", en: "Confirmation not saved: the server is unreachable now.", es: "Confirmación no guardada: el servidor no está disponible ahora." }); }
      });
  }

  /* ─── FETCH preparazioni profilate (funzione="composer") ─── */
  function mostraDispStato(txt, err) {
    dispBox.hidden = true;
    dispStato.hidden = false;
    dispStato.className = "stato" + (err ? " stato-err" : "");
    dispStato.innerHTML = txt;
  }
  function caricaDisponibili() {
    mostraDispStato(L({ it: "Carico le tue preparazioni salvate…", en: "Loading your saved preparations…", es: "Cargando tus preparaciones guardadas…" }));
    fetch("/v1/quaderno2/lista", { headers: hdrQuaderno() })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { status: r.status, body: d }; }); })
      .then(function (res) {
        var d = res.body || {};
        if (res.status === 401) {
          mostraDispStato(L({ it: "Il Quaderno non ti ha riconosciuto: le preparazioni profilate non sono disponibili ora. Puoi comunque creare la carta con voci libere.", en: "The Quaderno didn't recognise you: profiled preparations aren't available now. You can still build the card with free items.", es: "El Quaderno no te reconoció: las preparaciones perfiladas no están disponibles ahora. Aún puedes crear la carta con elementos libres." }), true);
          return;
        }
        if (res.status < 200 || res.status >= 300) {
          mostraDispStato(L({ it: "Non sono riuscito a leggere le preparazioni (errore " + res.status + "). Puoi creare la carta con voci libere.", en: "I couldn't read the preparations (error " + res.status + "). You can build the card with free items.", es: "No he podido leer las preparaciones (error " + res.status + "). Puedes crear la carta con elementos libres." }), true);
          return;
        }
        var record = Array.isArray(d.record) ? d.record : (Array.isArray(d) ? d : []);
        disponibili = record
          .filter(function (r) { return r && r.funzione === "composer"; })
          .map(function (r) {
            return {
              id: r.id,
              titolo: r.titolo || L({ it: "(senza titolo)", en: "(untitled)", es: "(sin título)" }),
              creato: (r.creato_at || "").slice(0, 10) || null
            };
          });
        if (!disponibili.length) {
          mostraDispStato(L({ it: "Non hai ancora preparazioni profilate. ", en: "You have no profiled preparations yet. ", es: "Aún no tienes preparaciones perfiladas. " }) +
            '<a class="lk" href="/componi-nuovo">' + L({ it: "Componine una", en: "Compose one", es: "Compón una" }) + "</a>" +
            L({ it: " — oppure aggiungi voci libere qui sopra.", en: " — or add free items above.", es: " — o añade elementos libres arriba." }));
          return;
        }
        dispStato.hidden = true;
        dispBox.hidden = false;
        renderDisp();
        portaDaComponi();
      })
      .catch(function () {
        mostraDispStato(L({ it: "Il server non è raggiungibile ora: preparazioni profilate non caricate. Le voci libere funzionano lo stesso.", en: "The server is unreachable now: profiled preparations not loaded. Free items still work.", es: "El servidor no está disponible ahora: preparaciones perfiladas no cargadas. Los elementos libres funcionan igual." }), true);
      });
  }

  /* ─── «PORTA NEL MENU» da Componi (C-5, collaudo 22/12) ───
     /menu-nuovo?ric=<id> arriva dal pulsante dopo il salvataggio in Componi: la preparazione
     appena salvata entra nella carta in costruzione, con lo stesso percorso di «+ nel menu»
     (aggiungiProfilata). Una volta sola: poi ?ric= si toglie dall'indirizzo. Nessun backend nuovo. */
  var _ricDaComponi = (function () {
    try { return new URLSearchParams(location.search).get("ric") || ""; } catch (e) { return ""; }
  })();
  function portaDaComponi() {
    if (!_ricDaComponi) return;
    var rid = _ricDaComponi;
    _ricDaComponi = "";
    try { history.replaceState(null, "", location.pathname); } catch (e) {}
    var p = null;
    disponibili.forEach(function (x) { if (x.id === rid) p = x; });
    if (p) {
      aggiungiProfilata(p, null);
      try { var mio = $("h-mio"); if (mio && mio.scrollIntoView) mio.scrollIntoView({ block: "start" }); } catch (e) {}
      return;
    }
    mostraEsito(L({ it: "Non trovo questa ricetta nel tuo Quaderno: aggiungila da «Mostra le mie ricette con le dosi».",
                    en: "I can't find this recipe in your Quaderno: add it from «Show my recipes with quantities».",
                    es: "No encuentro esta receta en tu Quaderno: añádela desde «Mostrar mis recetas con cantidades»." }), "err");
  }

  /* ─── SALVA il menu (crea o aggiorna) ─── */
  var salvaInCorso = false;
  function vociPayload() {
    return voci.map(function (v) {
      var o = { nome: v.nome };
      if (v.prezzo) o.prezzo = v.prezzo;
      if (v.descrizione) o.descrizione = v.descrizione;
      if (v.sezione) o.sezione = v.sezione;
      if (v.tipo === "profilata") {
        if (v.ricetta_id) o.ricetta_id = v.ricetta_id;
        if (v.ingredienti && v.ingredienti.length) o.ingredienti = v.ingredienti;
      }
      return o;
    });
  }
  function mostraEsito(html, tipo) {
    if (tipo === "pulisci") { salvaEsito.hidden = true; salvaEsito.innerHTML = ""; salvaEsito.className = "salva-esito"; return; }
    salvaEsito.hidden = false;
    salvaEsito.className = "salva-esito " + (tipo === "ok" ? "esito-ok" : "esito-err");
    salvaEsito.innerHTML = html;
  }
  function salvaMenu() {
    if (salvaInCorso) return;
    if (!voci.length) {
      mostraEsito(L({ it: "Aggiungi almeno una voce prima di salvare.", en: "Add at least one item before saving.", es: "Añade al menos un elemento antes de guardar." }), "err");
      return;
    }
    var tm = tipoMenu();
    var titolo = (inpNome.value || "").trim() || ("Menu — " + dataOggi());
    var locale = (inpLocale.value || "").trim();
    var payloadVoci = vociPayload();

    salvaInCorso = true;
    btnSalva.disabled = true;
    var testoOrig = btnSalva.textContent;
    btnSalva.textContent = L({ it: "Salvo…", en: "Saving…", es: "Guardando…" });
    mostraEsito("", "pulisci");

    // Prima volta, o tipo carta cambiato dopo la creazione -> /crea (cosi' tipo_menu è corretto,
    // es. l'auto-classificazione vini nel PDF). Altrimenti aggiorno con /salva.
    var nuovaCreazione = (!stato.mid || stato.tipoSalvato !== tm);
    var url, body;
    if (nuovaCreazione) {
      url = "/v1/menu/crea";
      body = { titolo: titolo, locale: locale, lingua: lang(), tipo_menu: tm, tema_grafico: design.template, voci: payloadVoci };
    } else {
      url = "/v1/menu/" + encodeURIComponent(stato.mid) + "/salva";
      body = { titolo: titolo, locale: locale, lingua: lang(), voci: payloadVoci };
    }

    fetch(url, {
      method: "POST",
      headers: hdrId({ "Content-Type": "application/json", "Accept": "application/json" }),
      body: JSON.stringify(body)
    })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { status: r.status, body: d }; }); })
      .then(function (res) {
        var d = res.body || {};
        var ok = res.status >= 200 && res.status < 300 && !d.errore;
        if (ok && nuovaCreazione && d.id) { stato.mid = d.id; stato.tipoSalvato = tm; }
        if (ok && !nuovaCreazione) { /* mid invariato */ }
        if (ok) {
          var h = '<div class="esito-t">✓ ' + L({ it: "Carta salvata", en: "Card saved", es: "Carta guardada" }) + "</div>";
          // voci salvate senza analisi (revisore 19/12, quarto giro): non dire «allergeni dedotti»
          var nonAn = Array.isArray(d.voci_non_analizzate) ? d.voci_non_analizzate : [];
          if (nonAn.length) {
            h += '<p class="esito-d">' + L({ it: "“%T” è salvata — %N voci. Allergeni non analizzati per: %V. Sulla carta e sul PDF queste voci sono segnate «allergeni non analizzati», con un avviso ai clienti. Per analizzarle, scrivi ingredienti o descrizione e salva di nuovo.", en: "“%T” is saved — %N items. Allergens not analysed for: %V. On the menu and the PDF these items are marked «allergens not analysed», with a notice for customers. To analyse them, add ingredients or a description and save again.", es: "“%T” está guardada — %N elementos. Alérgenos no analizados para: %V. En la carta y en el PDF estos elementos aparecen como «alérgenos no analizados», con un aviso para los clientes. Para analizarlos, escribe ingredientes o una descripción y vuelve a guardar." })
              .replace("%T", esc(titolo)).replace("%N", voci.length).replace("%V", esc(nonAn.join(", "))) + "</p>";
          } else {
            // PR onesta-utente: dedotti non vuol dire dichiarati; la conferma è qui sotto
            h += '<p class="esito-d">' + L({ it: "“%T” è salvata — %N voci. Gli allergeni sono dedotti dall'app: confermali piatto per piatto qui sotto prima che compaiano sulla carta pubblica.", en: "“%T” is saved — %N items. The allergens are deduced by the app: confirm them dish by dish below before they appear on the public menu.", es: "“%T” está guardada — %N elementos. Los alérgenos los deduce la app: confírmalos plato por plato aquí abajo antes de que aparezcan en la carta pública." })
              .replace("%T", esc(titolo)).replace("%N", voci.length) + "</p>";
          }
          // allergeni dedotti dal SOLO nome (revisore 19/12 notte): deduzione limitata, non verifica
          var dalNome = Array.isArray(d.voci_dedotte_dal_nome) ? d.voci_dedotte_dal_nome : [];
          if (dalNome.length) {
            h += '<p class="esito-d">' + L({ it: "Allergeni dedotti dal solo nome per: %V. È una deduzione limitata, non una verifica: la ricetta reale può contenere altri allergeni. Per un'analisi completa, scrivi gli ingredienti e salva di nuovo.", en: "Allergens deduced from the name only for: %V. It is a limited deduction, not a check: the actual recipe may contain other allergens. For a complete analysis, add the ingredients and save again.", es: "Alérgenos deducidos solo del nombre para: %V. Es una deducción limitada, no una verificación: la receta real puede contener otros alérgenos. Para un análisis completo, escribe los ingredientes y vuelve a guardar." })
              .replace("%V", esc(dalNome.join(", "))) + "</p>";
          }
          h += '<p class="esito-id">' + esc(stato.mid) + "</p>";
          mostraEsito(h, "ok");
          renderConferme(d.allergeni_voci);
          apriDesign();
        } else {
          var msg;
          if (sessioneScaduta(res.status, d)) msg = htmlSessioneScaduta();
          else if (res.status === 401) msg = L({ it: "Identità mancante: ricarica la pagina e riprova.", en: "Missing identity: reload the page and try again.", es: "Identidad ausente: recarga la página e inténtalo de nuevo." });
          else if (d && d.errore) msg = L({ it: "Non salvata: ", en: "Not saved: ", es: "No guardada: " }) + esc(String(d.errore));
          else msg = L({ it: "Non salvata (errore " + res.status + "). Riprova.", en: "Not saved (error " + res.status + "). Try again.", es: "No guardada (error " + res.status + "). Inténtalo de nuevo." });
          mostraEsito(msg, "err");
        }
      })
      .catch(function () {
        mostraEsito(L({ it: "Non salvata: il server non è raggiungibile ora. Nessun dato scritto.", en: "Not saved: the server is unreachable now. No data written.", es: "No guardada: el servidor no está disponible ahora. No se escribió ningún dato." }), "err");
      })
      .then(function () {
        salvaInCorso = false;
        btnSalva.disabled = (voci.length === 0);
        btnSalva.textContent = testoOrig;
      });
  }

  /* ─── PASSO DESIGN & ESPORT ─── */
  var templatiPDF = [
    { k: "essenziale", lab: { it: "Essenziale", en: "Essential", es: "Esencial" } },
    { k: "osteria", lab: { it: "Osteria", en: "Osteria", es: "Osteria" } },
    { k: "rivista", lab: { it: "Rivista", en: "Magazine", es: "Revista" } },
    { k: "griglia", lab: { it: "Griglia", en: "Grid", es: "Cuadrícula" } },
    { k: "scena", lab: { it: "Scena", en: "Stage", es: "Escena" } }
  ];
  function renderTemplati() {
    if (!dsTemplate) return;
    dsTemplate.innerHTML = "";
    templatiPDF.forEach(function (t) {
      var b = document.createElement("button");
      b.type = "button";
      b.className = "tpl-b" + (design.template === t.k ? " is-on" : "");
      b.textContent = L(t.lab);
      b.setAttribute("aria-pressed", design.template === t.k ? "true" : "false");
      b.addEventListener("click", function () {
        design.template = t.k;
        renderTemplati();
        aggiornaAnteprimaSoft();
      });
      dsTemplate.appendChild(b);
    });
  }
  function apriDesign() {
    if (!design3) return;
    design3.hidden = false;
    design3.classList.remove("is-stale");
    renderTemplati();
    try { design3.scrollIntoView({ behavior: "smooth", block: "start" }); } catch (e) {}
    aggiornaAnteprima();   // anteprima live: prima resa all'apertura dello step
  }
  function paramsEsport() {
    var p = new URLSearchParams();
    if (design.template) p.set("template", design.template);
    if (design.accent) p.set("accent", design.accent.replace(/^#/, ""));
    if (design.variante === "scuro") p.set("variante", "scuro");
    if (design.logoUrl) p.set("logo", design.logoUrl);
    if (design.footer) p.set("footer", design.footer);
    if (design.font && design.font !== "auto") p.set("font", design.font);
    return p.toString();
  }
  function urlRender() { return "/v1/menu/" + encodeURIComponent(stato.mid) + "/render?" + paramsEsport(); }
  function urlPdf() { return "/v1/menu/" + encodeURIComponent(stato.mid) + "/pdf?" + paramsEsport(); }

  function sincronizzaDesignDaUI() {
    if (dsAccent) design.accent = dsAccent.value || "";
    if (dsVariante) design.variante = dsVariante.value || "chiaro";
    if (dsFooter) design.footer = (dsFooter.value || "").trim();
    if (dsFont) design.font = dsFont.value || "auto";
  }
  function aggiornaAnteprima() {
    if (!stato.mid) return;
    sincronizzaDesignDaUI();
    if (previewFrame) { previewFrame.hidden = false; previewFrame.src = urlRender(); }
    if (linkRender) { linkRender.hidden = false; linkRender.href = urlRender(); }
  }
  // anteprima LIVE: ridisegna al cambio di leva, con debounce, senza salvataggi
  // (le leve grafiche sono solo query-string: il menu salvato non cambia)
  var _antiTimer = null;
  function aggiornaAnteprimaSoft() {
    if (!stato.mid || !design3 || design3.hidden) return;
    clearTimeout(_antiTimer);
    _antiTimer = setTimeout(aggiornaAnteprima, 300);
  }
  function scaricaPdf() {
    if (!stato.mid) return;
    sincronizzaDesignDaUI();
    // G1: il PDF è riservato al proprietario -> serve l'header d'identità, quindi
    // niente navigazione diretta: scarico con fetch e salvo il blob.
    fetch(urlPdf(), { headers: hdrId() })
      .then(function (r) {
        if (r.status === 401) {
          return r.json().catch(function () { return {}; }).then(function (d) {
            var er = new Error("401"); er.scaduta = sessioneScaduta(401, d); throw er;
          });
        }
        if (!r.ok) throw new Error(String(r.status));
        return r.blob();
      })
      .then(function (b) {
        var u = URL.createObjectURL(b), a = document.createElement("a");
        a.href = u; a.download = "menu.pdf";
        document.body.appendChild(a); a.click(); a.remove();
        setTimeout(function () { URL.revokeObjectURL(u); }, 10000);
      })
      .catch(function (e) {
        if (e && e.scaduta) { mostraEsito(htmlSessioneScaduta(), "err"); return; }
        mostraEsito(L({ it: "PDF non scaricato (", en: "PDF not downloaded (", es: "PDF no descargado (" }) +
          esc(String(e && e.message || "rete")) + "). " +
          L({ it: "Riprova.", en: "Try again.", es: "Inténtalo de nuevo." }), "err");
      });
  }

  /* upload logo -> url -> ?logo= */
  function caricaLogo(file) {
    if (!file) return;
    if (file.size > 3 * 1024 * 1024) {
      dsLogoStato.hidden = false; dsLogoStato.className = "ds-logo-stato err";
      dsLogoStato.textContent = L({ it: "Logo troppo grande (max 3MB).", en: "Logo too large (max 3MB).", es: "Logo demasiado grande (máx 3MB)." });
      return;
    }
    dsLogoStato.hidden = false; dsLogoStato.className = "ds-logo-stato";
    dsLogoStato.textContent = L({ it: "Carico il logo…", en: "Uploading logo…", es: "Subiendo el logo…" });
    var fd = new FormData();
    fd.append("file", file);
    fetch("/v1/menu/upload-logo", { method: "POST", headers: hdrId(), body: fd })
      .then(function (r) { return r.json().catch(function () { return {}; }).then(function (d) { return { status: r.status, body: d }; }); })
      .then(function (res) {
        var d = res.body || {};
        if (res.status >= 200 && res.status < 300 && d.url) {
          design.logoUrl = d.url;
          dsLogoStato.className = "ds-logo-stato ok";
          dsLogoStato.textContent = L({ it: "Logo caricato ✓", en: "Logo uploaded ✓", es: "Logo subido ✓" });
          if (dsLogoPrev) { dsLogoPrev.hidden = false; dsLogoPrev.src = d.url; }
          aggiornaAnteprimaSoft();
        } else if (sessioneScaduta(res.status, d)) {
          dsLogoStato.className = "ds-logo-stato err";
          dsLogoStato.innerHTML = htmlSessioneScaduta();
        } else {
          dsLogoStato.className = "ds-logo-stato err";
          dsLogoStato.textContent = L({ it: "Upload non riuscito: ", en: "Upload failed: ", es: "Subida fallida: " }) + esc(String(d.errore || res.status));
        }
      })
      .catch(function () {
        dsLogoStato.className = "ds-logo-stato err";
        dsLogoStato.textContent = L({ it: "Upload non riuscito: server non raggiungibile.", en: "Upload failed: server unreachable.", es: "Subida fallida: servidor no disponible." });
      });
  }

  /* ─── ri-traduzione al cambio lingua ─── */
  var _prima = true;
  window.onI18nApply = function () {
    if (_prima) { _prima = false; return; }
    renderSegTipo();
    renderVoci();
    renderTemplati();
    aggiornaSuggerimentoSezione();
    // ricarico lo stato testuale dell'area disponibili se è uno stato-messaggio
    if (dispStato && !dispStato.hidden) caricaDisponibili();
  };

  /* ─── STRUMENTI DEL BANCO (consolidati dal vecchio builder) ───
     accostamenti (grafo) · tecniche (disciplina) · filo · equilibrio · chiusura.
     Motori: /v1/menu/{proposte,tecniche,filo,analizza} · /v1/dolce-per-menu.
     Ragionano sulle voci della carta (ingredienti delle voci profilate). */
  function strumIngredienti() {
    var seen = {}, out = [];
    voci.forEach(function (v) {
      (v.ingredienti || []).forEach(function (x) {
        var n = (typeof x === "string" ? x : (x && x.nome) || "").trim();
        if (n && !seen[n.toLowerCase()]) { seen[n.toLowerCase()] = 1; out.push(n); }
      });
    });
    return out;
  }
  function strumDisc() {
    return ({ food: "cucina", pizze: "bakery", drink: "bar", vini: "cucina" })[stato.tipoUI] || "cucina";
  }
  function strumOut() { return $("strum-out"); }
  function strumPost(path, body, conQuaderno) {
    // conQuaderno: la chiamata legge il TUO listino (food cost) → identità del Quaderno, col token
    var h = conQuaderno ? hdrQuaderno({ "Content-Type": "application/json" })
                        : { "Content-Type": "application/json", "X-Device-Id": devId() };
    return fetch(path, { method: "POST", headers: h, body: JSON.stringify(body) })
      .then(function (r) { return r.json().catch(function () { return {}; }); });
  }

  function strumAccostamenti() {
    var out = strumOut(), ings = strumIngredienti();
    var lab = '<div class="strum-lab">◇ ' + L({ it: "Accostamenti dal grafo", en: "Pairings from the graph", es: "Combinaciones del grafo" }) + "</div>";
    if (ings.length < 2) {
      out.innerHTML = '<div class="strum-box">' + lab +
        '<div class="strum-fonte" style="margin-top:0;margin-bottom:9px">' + L({ it: "Servono almeno 2 ingredienti. Aggancia preparazioni profilate, o scrivili qui:", en: "Need at least 2 ingredients. Link profiled preparations, or type them:", es: "Hacen falta al menos 2 ingredientes. Vincula preparaciones perfiladas, o escríbelos:" }) + "</div>" +
        '<input class="strum-in" id="strum-acc-in" placeholder="'+_t('ph_ing_esempi4')+'"><button class="strum-go" id="strum-acc-go">' + L({ it: "Trova", en: "Find", es: "Buscar" }) + "</button></div>";
      $("strum-acc-go").addEventListener("click", function () {
        var v = ($("strum-acc-in").value || "").split(",").map(function (s) { return s.trim(); }).filter(Boolean);
        if (v.length >= 2) strumAccFetch(v);
      });
      return;
    }
    strumAccFetch(ings.slice(0, 10));
  }
  function strumAccFetch(ings) {
    var out = strumOut();
    out.innerHTML = '<div class="strum-box"><div class="strum-lab">◇ ' + L({ it: "Accostamenti dal grafo", en: "Pairings from the graph", es: "Combinaciones del grafo" }) + '</div><div class="strum-fonte" id="strum-acc-body">' + L({ it: "Cerco…", en: "Searching…", es: "Buscando…" }) + "</div></div>";
    strumPost("/v1/menu/proposte", { ingredienti: ings, tipo: "piatto" }).then(function (j) {
      var pr = (j && j.proposte) || [], body = $("strum-acc-body");
      if (!body) return;
      if (!pr.length) { body.textContent = L({ it: "Nessun accostamento forte tra questi ingredienti.", en: "No strong pairing among these ingredients.", es: "Ninguna combinación fuerte entre estos ingredientes." }); return; }
      body.innerHTML = pr.slice(0, 8).map(function (p) {
        var espl = p.esplorativa || p.robustezza === "da esplorare", c = (p.connessioni != null ? p.connessioni : "");
        return '<div class="strum-item"><span class="n">' + esc(p.nome || "") + "</span>" +
          (!espl && c !== "" ? '<span class="b">' + esc(String(c)) + " " + L({ it: "composti condivisi", en: "shared compounds", es: "compuestos compartidos" }) + "</span>" : '<div class="m">' + L({ it: "da esplorare al banco", en: "to explore at the bench", es: "por explorar" }) + "</div>") + "</div>";
      }).join("") + '<div class="strum-fonte">' + esc(j.fonte || "") + "</div>";
    }).catch(function () { var body = $("strum-acc-body"); if (body) body.textContent = L({ it: "Non raggiungibile ora.", en: "Unreachable now.", es: "No disponible." }); });
  }

  function strumTecniche() {
    var out = strumOut(), disc = strumDisc();
    out.innerHTML = '<div class="strum-box"><div class="strum-lab">◇ ' + L({ it: "Tecniche del banco — ", en: "Bench techniques — ", es: "Técnicas — " }) + esc(disc) + '</div><div class="strum-fonte" id="strum-tec-body">' + L({ it: "Cerco…", en: "Searching…", es: "Buscando…" }) + "</div></div>";
    strumPost("/v1/menu/tecniche", { disciplina: disc }).then(function (j) {
      var tec = (j && j.tecniche) || [], body = $("strum-tec-body");
      if (!body) return;
      if (!tec.length) { body.textContent = L({ it: "Nessuna tecnica col numero-bersaglio per questa disciplina.", en: "No technique with a target number for this discipline.", es: "Ninguna técnica con número objetivo." }); return; }
      body.innerHTML = tec.slice(0, 12).map(function (t) {
        return '<div class="strum-item"><span class="n">' + esc(t.nome || "") + "</span>" + (t.famiglia ? '<div class="m">' + esc(t.famiglia) + "</div>" : "") + (t.numeri ? '<span class="b">' + esc(t.numeri) + "</span>" : "") + "</div>";
      }).join("");
    }).catch(function () { var body = $("strum-tec-body"); if (body) body.textContent = L({ it: "Non raggiungibile ora.", en: "Unreachable now.", es: "No disponible." }); });
  }

  var _filoTipo = "ingrediente";
  function strumFilo() {
    var out = strumOut();
    out.innerHTML = '<div class="strum-box"><div class="strum-lab">◇ ' + L({ it: "Filo conduttore", en: "Through-line", es: "Hilo conductor" }) + "</div>" +
      '<div class="strum-fonte" style="margin-top:0;margin-bottom:9px">' + L({ it: "Scegli attorno a cosa ruota la carta. Matter mostra le preparazioni che reggono il filo.", en: "Pick what the card revolves around. Matter shows the preparations that hold the through-line.", es: "Elige en torno a qué gira la carta." }) + "</div>" +
      '<div class="strum-seg"><button id="strum-filo-ing" class="on" type="button">' + L({ it: "Ingrediente", en: "Ingredient", es: "Ingrediente" }) + '</button><button id="strum-filo-fen" type="button">' + L({ it: "Fenomeno", en: "Phenomenon", es: "Fenómeno" }) + "</button></div>" +
      '<input class="strum-in" id="strum-filo-in" placeholder="'+_t('ph_filo_pomodoro')+'"><button class="strum-go" id="strum-filo-go">' + L({ it: "Trova il filo", en: "Find the through-line", es: "Buscar el hilo" }) + "</button>" +
      '<div id="strum-filo-body" style="margin-top:11px"></div></div>';
    _filoTipo = "ingrediente";
    $("strum-filo-ing").addEventListener("click", function () { _filoTipo = "ingrediente"; $("strum-filo-ing").className = "on"; $("strum-filo-fen").className = ""; });
    $("strum-filo-fen").addEventListener("click", function () { _filoTipo = "fenomeno"; $("strum-filo-fen").className = "on"; $("strum-filo-ing").className = ""; });
    $("strum-filo-go").addEventListener("click", strumFiloGo);
  }
  function strumFiloGo() {
    var tema = ($("strum-filo-in").value || "").trim(), body = $("strum-filo-body");
    if (!tema || !body) return;
    body.innerHTML = '<div class="strum-fonte">' + L({ it: "Cerco…", en: "Searching…", es: "Buscando…" }) + "</div>";
    strumPost("/v1/menu/filo", { tema: tema, tipo_filo: _filoTipo, preparazioni: [] }).then(function (j) {
      var sug = (j && j.suggeriti_per_il_filo) || [];
      if (!sug.length) { body.innerHTML = '<div class="strum-fonte">' + L({ it: "Nessuna preparazione regge il filo «", en: "No preparation holds the through-line «", es: "Ninguna preparación sostiene el hilo «" }) + esc(tema) + "». " + L({ it: "Prova un tema più comune.", en: "Try a more common theme.", es: "Prueba un tema más común." }) + "</div>"; return; }
      body.innerHTML = '<div class="strum-lab" style="margin-bottom:8px">' + L({ it: "Preparazioni che reggono «", en: "Preparations holding «", es: "Preparaciones que sostienen «" }) + esc(tema) + "»</div>" +
        sug.map(function (n) { return '<div class="strum-item"><span class="n">' + esc(n) + "</span></div>"; }).join("") +
        '<div class="strum-fonte">' + L({ it: "Dall'archivio preparazioni di Matter.", en: "From Matter's preparation archive.", es: "Del archivo de preparaciones de Matter." }) + "</div>";
    }).catch(function () { body.innerHTML = '<div class="strum-fonte">' + L({ it: "Non raggiungibile ora.", en: "Unreachable now.", es: "No disponible." }) + "</div>"; });
  }

  function strumEquilibrio() {
    var out = strumOut();
    if (voci.length < 2) { out.innerHTML = '<div class="strum-box"><div class="strum-fonte" style="margin-top:0">' + L({ it: "Aggiungi almeno 2 voci per analizzare l'equilibrio.", en: "Add at least 2 items to analyse the balance.", es: "Añade al menos 2 elementos para analizar el equilibrio." }) + "</div></div>"; return; }
    out.innerHTML = '<div class="strum-box"><div class="strum-lab">◇ ' + L({ it: "Equilibrio della carta", en: "Card balance", es: "Equilibrio de la carta" }) + '</div><div class="strum-fonte" id="strum-eq-body">' + L({ it: "Analizzo…", en: "Analysing…", es: "Analizando…" }) + "</div></div>";
    var payload = voci.map(function (v) { return { nome: v.nome, ingredienti: (v.ingredienti || []).map(function (x) { return typeof x === "string" ? x : (x && x.nome) || ""; }) }; });
    strumPost("/v1/menu/analizza", { voci: payload }).then(function (j) {
      var body = $("strum-eq-body"); if (!body) return;
      if (j && j.errore) { body.textContent = L({ it: "Analisi non disponibile ora.", en: "Analysis unavailable now.", es: "Análisis no disponible." }); return; }
      var bil = (j && j.bilanciamento) || {}, mod = (j && j.modifiche_consigliate) || [];
      var senza = voci.filter(function (v) { return !(v.ingredienti && v.ingredienti.length); }).length;
      var rows = ["carne", "pesce", "vegetariano", "dolce"].map(function (k) { return '<div class="strum-item"><span class="n">' + esc(k) + '</span><span class="b">' + (bil[k] || 0) + "</span></div>"; }).join("");
      var html = rows + (j.ripetizione_ingredienti_pct != null ? '<div class="strum-item"><span class="n">' + L({ it: "ripetizione ingredienti", en: "ingredient repetition", es: "repetición de ingredientes" }) + '</span><span class="b">' + j.ripetizione_ingredienti_pct + "%</span></div>" : "");
      if (mod.length) html += '<div class="strum-lab" style="margin-top:11px">' + L({ it: "Cosa migliorare", en: "What to improve", es: "Qué mejorar" }) + "</div>" + mod.map(function (m) { return '<div class="strum-item"><span class="m">→ ' + esc(m) + "</span></div>"; }).join("");
      else html += '<div class="strum-fonte">' + L({ it: "✓ Carta equilibrata.", en: "✓ Balanced card.", es: "✓ Carta equilibrada." }) + "</div>";
      if (senza) html += '<div class="strum-fonte">⚠ ' + senza + " " + L({ it: "voci senza ingredienti: l'equilibrio qui è indicativo.", en: "items without ingredients: the balance here is indicative.", es: "elementos sin ingredientes: el equilibrio aquí es indicativo." }) + "</div>";
      body.innerHTML = html;
    }).catch(function () { var body = $("strum-eq-body"); if (body) body.textContent = L({ it: "Non raggiungibile ora.", en: "Unreachable now.", es: "No disponible." }); });
  }

  function strumChiusura() {
    var out = strumOut();
    if (!voci.length) { out.innerHTML = '<div class="strum-box"><div class="strum-fonte" style="margin-top:0">' + L({ it: "Aggiungi qualche voce prima.", en: "Add a few items first.", es: "Añade algunos elementos primero." }) + "</div></div>"; return; }
    out.innerHTML = '<div class="strum-box"><div class="strum-lab">◇ ' + L({ it: "Come chiudere il menu", en: "How to close the menu", es: "Cómo cerrar el menú" }) + '</div><div class="strum-fonte" id="strum-chiu-body">' + L({ it: "Cerco la chiusura…", en: "Finding the close…", es: "Buscando el cierre…" }) + "</div></div>";
    strumPost("/v1/dolce-per-menu", { voci: voci.map(function (v) { return v.nome; }) }).then(function (j) {
      var body = $("strum-chiu-body"); if (!body) return;
      var dess = j && j.dessert_consigliato;
      if (!dess) { body.textContent = L({ it: "Nessun suggerimento di chiusura per ora.", en: "No closing suggestion for now.", es: "Ninguna sugerencia de cierre por ahora." }); return; }
      var lista = Array.isArray(dess) ? dess : [dess];
      body.innerHTML = lista.map(function (x) {
        var nome = typeof x === "string" ? x : (x.nome || ""), perche = typeof x === "object" ? (x.perche || "") : "";
        return '<div class="strum-item"><span class="n">' + esc(nome) + "</span>" + (perche ? '<div class="m">' + esc(perche) + "</div>" : "") + "</div>";
      }).join("");
    }).catch(function () { var body = $("strum-chiu-body"); if (body) body.textContent = L({ it: "Non raggiungibile ora.", en: "Unreachable now.", es: "No disponible." }); });
  }

  // DRINK COST (recupero funzione sepolta, revisore #2): per una carta drink il food cost
  // va in dosi (ml), non in grammi. Instrada su /v1/drink-cost (prezzi €/litro da bar),
  // convertendo cl→ml. Onesto dove manca un prezzo/dose: lo dichiara, non lo inventa.
  function _mlDaIngr(x) {
    if (typeof x === "string") return { nome: x, ml: 0 };
    var q = parseFloat(String(x.quantita != null ? x.quantita : "").replace(",", ".")) || 0;
    var u = String(x.unita || "").toLowerCase().trim();
    if (u === "cl") q = q * 10;           // cl → ml
    else if (u === "oz") q = q * 29.57;   // oz → ml
    // ml, o unità vuota: si assume ml (dose da bar)
    return { nome: x.nome || "", ml: Math.round(q * 100) / 100 };
  }
  function strumDrinkCost() {
    var out = strumOut();
    out.innerHTML = '<div class="strum-box"><div class="strum-lab">◇ ' + L({ it: "Drink cost della carta", en: "Card drink cost", es: "Drink cost de la carta" }) + '</div><div class="strum-fonte" id="strum-fc-body">' + L({ it: "Calcolo…", en: "Computing…", es: "Calculando…" }) + "</div></div>";
    Promise.all(voci.map(function (v) {
      var ingr = (v.ingredienti || []).map(_mlDaIngr).filter(function (i) { return i.nome; });
      if (!ingr.length) return Promise.resolve({ nome: v.nome, _vuoto: true });
      return strumPost("/v1/drink-cost", { nome: v.nome, ingredienti: ingr }).then(function (j) {
        return { nome: v.nome, costo: (j && j.costo_ingredienti != null) ? j.costo_ingredienti : null, mancanti: (j && j.ingredienti_senza_prezzo) || 0, nvoci: ingr.length };
      }).catch(function () { return { nome: v.nome, _err: true }; });
    })).then(function (ris) {
      var body = $("strum-fc-body"); if (!body) return;
      var tot = 0, nok = 0;
      var rows = ris.map(function (x) {
        if (x._vuoto) return '<div class="strum-item"><span class="n">' + esc(x.nome) + ' — <span class="b">—</span></span><div class="m">' + L({ it: "serve una preparazione profilata con le dosi in ml", en: "needs a profiled preparation with ml amounts", es: "necesita una preparación con dosis en ml" }) + "</div></div>";
        if (x._err || x.costo == null) return '<div class="strum-item"><span class="n">' + esc(x.nome) + ' — <span class="b">—</span></span><div class="m">' + L({ it: "prezzi insufficienti per un calcolo onesto", en: "not enough prices for an honest calc", es: "precios insuficientes" }) + "</div></div>";
        tot += Number(x.costo); nok++;
        var nota = x.mancanti ? (x.mancanti + " " + L({ it: "su", en: "of", es: "de" }) + " " + x.nvoci + " " + L({ it: "senza prezzo", en: "without price", es: "sin precio" })) : L({ it: "dosi × prezzi €/litro", en: "doses × €/litre prices", es: "dosis × precios €/litro" });
        return '<div class="strum-item"><span class="n">' + esc(x.nome) + ' — <span class="b">€ ' + Number(x.costo).toFixed(2) + '</span></span><div class="m">' + esc(nota) + "</div></div>";
      }).join("");
      var totLab = nok ? ('<div class="strum-lab" style="margin-top:11px">' + L({ it: "Totale drink calcolabili: ", en: "Total of computable drinks: ", es: "Total de tragos calculables: " }) + "€ " + tot.toFixed(2) + " · " + nok + "/" + voci.length + "</div>") : "";
      body.innerHTML = rows + totLab + '<div class="strum-fonte">' + L({ it: "Prezzi medi di distribuzione (orientativi). Aggiungi ghiaccio/guarnizione e usa i prezzi del tuo fornitore per il dato reale. Dove manca un prezzo o una dose, è dichiarato — mai inventato.", en: "Average distribution prices (indicative). Add ice/garnish and use your supplier's prices for the real figure. Where a price or dose is missing, it's declared — never invented.", es: "Precios medios de distribución (orientativos). Añade hielo/guarnición y usa los precios de tu proveedor para el dato real. Donde falta un precio o una dosis, se declara — nunca se inventa." }) + "</div>";
    });
  }
  function strumFoodCost() {
    var out = strumOut();
    if (!voci.length) { out.innerHTML = '<div class="strum-box"><div class="strum-fonte" style="margin-top:0">' + L({ it: "Aggiungi qualche voce prima.", en: "Add a few items first.", es: "Añade algunos elementos primero." }) + "</div></div>"; return; }
    // Carta drink → drink cost (dosi ml). Carta cibo/forno → food cost (grammi).
    if (strumDisc() === "bar") { strumDrinkCost(); return; }
    out.innerHTML = '<div class="strum-box"><div class="strum-lab">◇ ' + L({ it: "Food cost della carta", en: "Card food cost", es: "Food cost de la carta" }) + '</div><div class="strum-fonte" id="strum-fc-body">' + L({ it: "Calcolo…", en: "Computing…", es: "Calculando…" }) + "</div></div>";
    // PR food-cost-piatto: la descrizione va al server, che ne legge le grammature scritte
    // («spaghetti 100 g, pomodoro 150 g») quando la voce non ha dosi dalle preparazioni.
    var payload = voci.map(function (v) { return { nome: v.nome, ingredienti: v.ingredienti || [], descrizione: v.descrizione || "" }; });
    strumPost("/v1/menu/food-cost", { voci: payload }, true).then(function (j) {
      var body = $("strum-fc-body"); if (!body) return;
      var vv = (j && j.voci) || [];
      var rows = vv.map(function (x, i) { return fcVoceHtml(x, voci[i] || {}); }).join("");
      var tot = (j.totale_calcolato != null) ? ('<div class="strum-lab" style="margin-top:11px">' + L({ it: "Totale voci calcolabili: ", en: "Total of computable items: ", es: "Total de elementos calculables: " }) + "€ " + Number(j.totale_calcolato).toFixed(2) + " · " + j.n_calcolate + "/" + j.n_voci + "</div>") : "";
      body.innerHTML = rows + tot + '<div class="strum-fonte">' + esc(j.fonte || "") + ". " + L({ it: "Dove manca un prezzo o una dose, è dichiarato — mai inventato.", en: "Where a price or amount is missing, it's declared — never invented.", es: "Donde falta un precio o una dosis, se declara — nunca se inventa." }) + "</div>";
    }).catch(function () { var body = $("strum-fc-body"); if (body) body.textContent = L({ it: "Non raggiungibile ora.", en: "Unreachable now.", es: "No disponible." }); });
  }
  // € con la virgola in IT/ES
  function fcEur(x, riga) { var n = Number(x); var t = (riga && n > 0 && n < 0.01) ? n.toFixed(3) : n.toFixed(2); return "€ " + (lang() === "en" ? t : t.replace(".", ",")); }
  function fcNum(x) { var t = String(Math.round(Number(x) * 100) / 100); return lang() === "en" ? t : t.replace(".", ","); }
  // riga del Menu → riga del calcolatore: quantità nell'unità del prezzo (g ↔ €/kg, ml ↔ €/l, pezzi ↔ €/pezzo)
  function fcRigaCalcolatore(r) {
    var q = parseFloat(String(r.quantita == null ? "" : r.quantita).replace(",", "."));
    var u = String(r.unita || "").toLowerCase();
    if (!isFinite(q)) return { n: r.nome, q: null, u: "kg" };
    if (u === "kg") return { n: r.nome, q: q * 1000, u: "kg" };
    if (u === "ml") return { n: r.nome, q: q, u: "l" };
    if (u === "cl") return { n: r.nome, q: q * 10, u: "l" };
    if (u === "l") return { n: r.nome, q: q * 1000, u: "l" };
    if (u === "pz") return { n: r.nome, q: q, u: "pz" };
    if (u === "g" || u === "gr") return { n: r.nome, q: q, u: "kg" };
    return { n: r.nome, q: null, u: "kg" };   // unità non chiara: la quantità la rimette l'utente
  }
  function fcPrezzoVoce(p) {
    var t = String(p || "").replace(/[^0-9.,]/g, "").replace(",", ".");
    var n = parseFloat(t);
    return (isFinite(n) && n > 0) ? n : null;
  }
  // link al calcolatore con le righe precompilate (nell'hash: non va al server). Nessun prezzo
  // di riferimento viene copiato: i prezzi li mette l'utente (o arrivano dal suo listino).
  function fcLinkCalcolatore(x, v) {
    var righe = (x.righe || []).map(fcRigaCalcolatore);
    if (!righe.length) {
      righe = (v.ingredienti || []).map(function (i) { return { n: (typeof i === "string" ? i : (i && i.nome) || ""), q: null, u: "kg" }; })
        .filter(function (r) { return r.n; });
    }
    var d = { n: v.nome || x.nome || "", r: righe.slice(0, 40) };
    var pv = fcPrezzoVoce(v.prezzo); if (pv != null) d.pv = pv;
    return "/banco/food-cost#d=" + encodeURIComponent(JSON.stringify(d));
  }
  function fcVoceHtml(x, v) {
    var cost = (x.costo != null) ? fcEur(x.costo) : "—";
    var fonteTxt = x.fonte === "tuo" ? L({ it: "prezzi tuoi", en: "your prices", es: "tus precios" })
      : x.fonte === "misto" ? L({ it: "prezzi misti", en: "mixed prices", es: "precios mixtos" })
      : L({ it: "prezzi di riferimento (orientativi)", en: "reference prices (indicative)", es: "precios de referencia" });
    var sotto = [];
    if (x.costo != null) {
      sotto.push(fonteTxt);
      if (x.parziale) sotto.push(L({ it: "parziale: ", en: "partial: ", es: "parcial: " }) + x.righe_con_costo + "/" + x.righe_totali + " " + L({ it: "righe con prezzo e quantità", en: "lines with price and amount", es: "líneas con precio y cantidad" }));
    } else if (x.stato === "senza_grammature") {
      sotto.push(L({ it: "Nessuna dose: scrivi le grammature nella descrizione (es. «spaghetti 100 g, pomodoro 150 g»), oppure apri il calcolatore qui sotto.", en: "No amounts: write them in the description (e.g. «spaghetti 100 g, tomato 150 g»), or open the calculator below.", es: "Sin dosis: escríbelas en la descripción (p. ej. «espaguetis 100 g, tomate 150 g»), o abre la calculadora abajo." }));
    } else {
      sotto.push(L({ it: "prezzi insufficienti per un calcolo onesto", en: "not enough prices for an honest calc", es: "precios insuficientes para un cálculo honesto" }));
      if (x.costo_parziale != null) sotto.push(L({ it: "totale parziale, solo le righe con prezzo: ", en: "partial total, priced lines only: ", es: "total parcial, solo las líneas con precio: " }) + fcEur(x.costo_parziale) + " — " + L({ it: "non è il costo del piatto", en: "not the dish cost", es: "no es el costo del plato" }));
    }
    if (x.grammature_da_descrizione) sotto.push(L({ it: "dosi lette dalla descrizione", en: "amounts read from the description", es: "dosis leídas de la descripción" }));
    var dett = (x.righe || []).map(function (r) {
      var q = (r.quantita != null && r.quantita !== "") ? (" " + fcNum(r.quantita) + (r.unita ? " " + r.unita : "")) : "";
      var dx = (r.costo != null) ? fcEur(r.costo, true)
        : (r.mancante === "prezzo" ? L({ it: "prezzo mancante", en: "price missing", es: "falta el precio" }) : L({ it: "quantità mancante", en: "amount missing", es: "falta la cantidad" }));
      return "<li>" + esc(r.nome) + esc(q) + " · " + '<span class="' + (r.costo != null ? "fc-ok" : "fc-manca") + '">' + esc(dx) + "</span></li>";
    }).join("");
    var link = '<a class="strum-link" href="' + esc(fcLinkCalcolatore(x, v)) + '">' + L({ it: "Apri nel calcolatore (righe precompilate) →", en: "Open in the calculator (lines pre-filled) →", es: "Abrir en la calculadora (líneas rellenadas) →" }) + "</a>";
    return '<div class="strum-item fc-voce"><span class="n">' + esc(x.nome) + ' — <span class="b">' + cost + '</span></span><div class="m">' + esc(sotto.join(" · ")) + "</div>" +
      (dett ? '<ul class="fc-righe">' + dett + "</ul>" : "") + '<div class="m">' + link + "</div></div>";
  }

  /* ─── NAMING: proponi un nome di fantasia dagli ingredienti (descrizione) ─── */
  function proponiNome() {
    var out = $("vl-naming-out"), btn = $("vl-naming");
    var desc = ($("vl-desc").value || "").trim();
    var ings = desc.split(/[,;\n]+/).map(function (s) { return s.trim(); }).filter(Boolean);
    if (!out) return;
    out.hidden = false;
    if (ings.length < 1) { out.textContent = L({ it: "Scrivi prima gli ingredienti nella descrizione, poi riprova.", en: "Write the ingredients in the description first, then retry.", es: "Escribe primero los ingredientes en la descripción, luego reinténtalo." }); return; }
    if (btn) btn.disabled = true;
    out.textContent = L({ it: "Penso a un nome…", en: "Thinking of a name…", es: "Pensando un nombre…" });
    var disc = strumDisc();
    strumPost("/v1/menu/naming", { ingredienti: ings, disciplina: disc }).then(function (j) {
      if (btn) btn.disabled = false;
      if (j && j.errore === "troppe_richieste") { out.textContent = L({ it: "Troppe richieste in poco tempo. Aspetta un minuto e riprova.", en: "Too many requests in a short time. Wait a minute and try again.", es: "Demasiadas solicitudes en poco tiempo. Espera un minuto y vuelve a intentarlo." }); return; }
      var nome = (j && j.nome || "").trim();
      if (!nome) { out.textContent = L({ it: "Nessun nome convincente — scrivilo tu.", en: "No convincing name — write it yourself.", es: "Ningún nombre convincente — escríbelo tú." }); return; }
      $("vl-nome").value = nome;
      out.innerHTML = "✓ " + L({ it: "Proposto: ", en: "Suggested: ", es: "Propuesto: " }) + "<b>" + esc(nome) + "</b> — " + L({ it: "modificalo se vuoi.", en: "edit it if you like.", es: "edítalo si quieres." });
    }).catch(function () { if (btn) btn.disabled = false; out.textContent = L({ it: "Non raggiungibile ora.", en: "Unreachable now.", es: "No disponible." }); });
  }

  /* ─── PROPOSTE DA FOTO: riconosci gli ingredienti da una foto (Vision, gratis) ─── */
  function riconosciFoto(files) {
    if (!files || !files.length) return;
    var out = $("vl-foto-out"); if (!out) return;
    out.hidden = false;
    // revisione interna #879, quinto giro (P1-2): un HEIC (scelto con File) si ferma qui, con un messaggio chiaro
    var FF = (typeof window !== "undefined") ? window.FotoFormato : null;
    if (FF && FF.qualcunoHeic(files)) {
      out.textContent = FF.messaggioHeic(window._lang || "it");
      return;
    }
    out.textContent = L({ it: "Riconosco gli ingredienti…", en: "Recognising the ingredients…", es: "Reconociendo los ingredientes…" });
    var fd = new FormData();
    for (var i = 0; i < Math.min(files.length, 6); i++) fd.append("immagini", files[i]);
    fetch("/v1/menu/riconosci-ingredienti", { method: "POST", headers: { "X-Device-Id": devId() }, body: fd })
      .then(function (r) { return r.json().catch(function () { return {}; }); })
      .then(function (j) {
        if (j && j.errore === "troppe_richieste") { out.textContent = L({ it: "Troppe richieste in poco tempo. Aspetta un minuto e riprova.", en: "Too many requests in a short time. Wait a minute and try again.", es: "Demasiadas solicitudes en poco tiempo. Espera un minuto y vuelve a intentarlo." }); return; }
        var ings = (j && j.ingredienti) || [];
        if (!ings.length) { out.textContent = L({ it: "Nessun ingrediente riconosciuto. Riprova con una foto più chiara.", en: "No ingredient recognised. Try a clearer photo.", es: "Ningún ingrediente reconocido. Prueba con una foto más clara." }); return; }
        var nomi = ings.map(function (x) { return x.nome; });
        var d = $("vl-desc"); if (d) d.value = nomi.join(", ");
        out.innerHTML = L({ it: "Riconosciuti: ", en: "Recognised: ", es: "Reconocidos: " }) +
          ings.map(function (x) { return '<span class="strum-chip">' + esc(x.nome) + "</span>"; }).join("") +
          '<div class="strum-fonte" style="margin-top:6px">' + L({ it: "Li ho messi nella descrizione: dai un nome e aggiungi la voce, oppure guarda gli ", en: "I put them in the description: give it a name and add the item, or see the ", es: "Los puse en la descripción: dale un nombre y añade el elemento, o mira las " }) +
          '<a class="lk" id="vl-foto-acc" href="#">' + L({ it: "accostamenti", en: "pairings", es: "combinaciones" }) + "</a>.</div>";
        var acc = $("vl-foto-acc");
        if (acc) acc.addEventListener("click", function (e) { e.preventDefault(); strumAccFetch(nomi.slice(0, 10)); var so = $("strum-out"); if (so) so.scrollIntoView({ behavior: "smooth", block: "start" }); });
      })
      .catch(function () { out.textContent = L({ it: "Riconoscimento non riuscito ora.", en: "Recognition failed now.", es: "Reconocimiento fallido ahora." }); });
  }

  /* ─── avvio ─── */
  function init() {
    segTipo = $("seg-tipo");
    inpNome = $("menu-nome"); inpLocale = $("menu-locale");
    btnAddLibera = $("vl-add");
    dispStato = $("disp-stato"); dispBox = $("disp");
    dispToggle = $("disp-toggle"); dispWrap = $("disp-wrap");
    vuoto = $("mio-vuoto"); lista = $("voci");
    btnSalva = $("btn-salva"); salvaEsito = $("salva-esito"); confAll = $("conf-all");
    design3 = $("design"); dsTemplate = $("ds-template"); dsAccent = $("ds-accent");
    dsVariante = $("ds-variante");
    dsFooter = $("ds-footer"); dsFont = $("ds-font");
    dsLogoInput = $("ds-logo-input"); dsLogoStato = $("ds-logo-stato"); dsLogoPrev = $("ds-logo-prev");
    previewFrame = $("preview-frame"); btnAnteprima = $("btn-anteprima"); btnPdf = $("btn-pdf"); linkRender = $("link-render");

    renderSegTipo();
    aggiornaSuggerimentoSezione();
    renderVoci();

    if (btnAddLibera) btnAddLibera.addEventListener("click", aggiungiLibera);
    // invio sul campo nome aggiunge la voce
    var nomeF = $("vl-nome");
    if (nomeF) nomeF.addEventListener("keydown", function (e) { if (e.key === "Enter") { e.preventDefault(); aggiungiLibera(); } });

    if (dispToggle && dispWrap) {
      dispToggle.addEventListener("click", function () {
        var aperto = dispWrap.hidden;
        dispWrap.hidden = !aperto;
        dispToggle.setAttribute("aria-expanded", aperto ? "true" : "false");
        dispToggle.classList.toggle("is-open", aperto);
        if (aperto && !disponibili.length && dispStato && dispStato.hidden !== false) {
          // primo apri: carico
        }
      });
    }

    if (btnSalva) btnSalva.addEventListener("click", salvaMenu);
    if (btnAnteprima) btnAnteprima.addEventListener("click", aggiornaAnteprima);
    if (btnPdf) btnPdf.addEventListener("click", scaricaPdf);
    if (dsLogoInput) dsLogoInput.addEventListener("change", function () { caricaLogo(dsLogoInput.files && dsLogoInput.files[0]); });
    // anteprima live: ogni leva grafica ridisegna (debounce in aggiornaAnteprimaSoft)
    if (dsAccent) dsAccent.addEventListener("input", aggiornaAnteprimaSoft);
    if (dsVariante) dsVariante.addEventListener("change", aggiornaAnteprimaSoft);
    if (dsFont) dsFont.addEventListener("change", aggiornaAnteprimaSoft);
    if (dsFooter) dsFooter.addEventListener("input", aggiornaAnteprimaSoft);

    // strumenti del banco (builder unico)
    var _s;
    if ((_s = $("strum-acc"))) _s.addEventListener("click", strumAccostamenti);
    if ((_s = $("strum-tec"))) _s.addEventListener("click", strumTecniche);
    if ((_s = $("strum-filo"))) _s.addEventListener("click", strumFilo);
    if ((_s = $("strum-eq"))) _s.addEventListener("click", strumEquilibrio);
    if ((_s = $("strum-chiu"))) _s.addEventListener("click", strumChiusura);
    if ((_s = $("strum-fc"))) _s.addEventListener("click", strumFoodCost);
    if ((_s = $("vl-naming"))) _s.addEventListener("click", proponiNome);
    if ((_s = $("vl-foto-input"))) _s.addEventListener("change", function () { riconosciFoto(this.files); });

    caricaDisponibili();
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", init);
  } else {
    init();
  }
})();
