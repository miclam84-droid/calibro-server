# -*- coding: utf-8 -*-
# Grafiche deterministiche della carta — layout disegnati a mano, applicati dal codice.
# L'AI mette solo il CONTENUTO; il design è fisso e di qualità garantita.
# Template token-driven: struttura (essenziale/osteria/rivista/griglia/scena) + token
# identità del locale (accent, variante chiaro/scuro, font). Stesso impianto, identità diverse.
# render_carta(template, dati) -> HTML completo (web/QR; lo stesso HTML va al PDF-service).
#
# dati = {
#   "titolo": str, "locale": str, "note": str, "logo": url|"", "footer": str|"",
#   "accent": "#rrggbb"|"",        # override colore brand del ristoratore
#   "variante": "chiaro"|"scuro",  # token tema (default: chiaro; scena default scuro-friendly)
#   "font": "classica|grazia|moderna|espressiva"|"",  # coppia font (vuoto = default dell'impianto)
#   "sezioni": [ (nome_sezione, [voce, ...]), ... ],
#   "legenda": [ (id_allergene, nome), ... ],    # già filtrata sugli allergeni usati
#   "da_verificare": [ (nome_piatto, [nome_allergene, ...]), ... ],  # possibili, sezione separata
#   "lingua": "it"|"en"|"es",       # lingua del menu per legenda e «da verificare» (default it)
#   "allergeni_manuali": bool,      # qualche piatto ha allergeni inseriti a mano dal ristoratore
#   "avviso_preesistente": bool,    # voci salvate prima del 19/12: avviso al cliente in alto (#797)
#   "avviso_informazioni_insufficienti": bool,  # voci «non analizzate» da questa versione
#   "avviso_dedotte_dal_nome": bool,            # voci con allergeni dedotti dal solo nome
#   "segna_non_analizzate": bool,   # segna le voci senza `allergeni_fonte` («allergeni non analizzati»)
#   "segna_dedotte_dal_nome": bool, # segna le voci `dedotta_dal_nome` («allergeni dedotti dal nome»)
#   "avviso_in_verifica": bool,     # qualche voce non confermata dal ristoratore (PR onesta-utente)
# }
# Le voci arrivano già filtrate da menu_builder.voci_per_il_pubblico: una voce non confermata
# ha `allergeni_in_verifica` e nessun allergene né bollino.
# voce = { "nome","prezzo","descrizione","allergeni":[int], "dieta":{vegano,vegetariano,senza_glutine,senza_lattosio} }
import html as _h


def _esc(s):
    return _h.escape(str(s or ""))


def _allnum(a):
    a = [x for x in (a or [])]
    return f'<sup class="al">{",".join(str(n) for n in sorted(a))}</sup>' if a else ""


def _diet_txt(d):
    """Regimi come testo sobrio (non pillole). Solo i flag veri."""
    d = d or {}
    out = []
    if d.get("vegano"):
        out.append("vegano")
    elif d.get("vegetariano"):
        out.append("vegetariano")
    if d.get("senza_glutine"):
        out.append("senza glutine")
    if d.get("senza_lattosio"):
        out.append("senza lattosio")
    return " · ".join(out)


def _valid_hex(c):
    c = (c or "").strip().lstrip("#")
    if len(c) in (3, 6) and all(ch in "0123456789abcdefABCDEF" for ch in c):
        return "#" + c
    return ""


# Revisore 19/12, terzo giro: i «possibili» restano visibili sulla carta pubblica, ma la
# distinzione grafica e semantica deve essere inequivocabile:
#   «Allergeni presenti» = informazione certa dagli ingredienti (numeri accanto al piatto);
#   «Da verificare»      = possibile presenza, da controllare su etichetta o ricetta effettiva.
# Non due elenchi equivalenti: la legenda resta il «foot» del template; «Da verificare» è un
# riquadro tratteggiato, in corsivo, senza grassetti, con la spiegazione PRIMA dei piatti.
# Testi usati anche dal PDF di riserva (menu_builder.menu_pdf), nella lingua del menu.
# PR onesta-utente (audit FE-02, 27/12): la legenda compare solo per i piatti che il ristoratore
# ha confermato (menu_builder.conferma_valida). Prima diceva «Informazione certa, in base agli
# ingredienti dichiarati dal ristoratore» anche per allergeni dedotti dall'app e mai confermati.
# La responsabilità dell'informazione è dell'operatore (D.Lgs 231/2017, art. 19).
LEGENDA_TESTI = {
    "it": ("Allergeni presenti",
           "Allergeni dichiarati dal ristoratore, che li ha confermati piatto per piatto: i numeri "
           "accanto a ogni piatto indicano gli allergeni presenti (Reg. UE 1169/2011)."),
    "en": ("Allergens present",
           "Allergens declared by the restaurant, which confirmed them dish by dish: the numbers "
           "next to each dish indicate the allergens present (EU Reg. 1169/2011)."),
    "es": ("Alérgenos presentes",
           "Alérgenos declarados por el restaurante, que los ha confirmado plato por plato: los "
           "números junto a cada plato indican los alérgenos presentes (Reg. UE 1169/2011)."),
}
DA_VERIFICARE_TESTI = {
    "it": {"titolo": "Da verificare", "sottotitolo": "Possibile presenza, non accertata",
           "spiegazione": "Questi non sono allergeni presenti: sono possibili presenze, che "
                          "dipendono dalla marca o dalla ricetta effettiva e vanno controllate "
                          "sull'etichetta o sulla ricetta. Un allergene che non compare tra gli "
                          "«Allergeni presenti» non è una garanzia di assenza: chiedere al personale.",
           "possibile": "possibile",
           "non_completa": "Questa sezione non è una verifica completa del piatto: gli allergeni "
                           "sono dichiarati dal ristoratore.",
           "manuali": "I piatti con allergeni inseriti a mano dal ristoratore non sono stati "
                      "analizzati e non compaiono in questa sezione."},
    "en": {"titolo": "To be checked", "sottotitolo": "Possible presence, not confirmed",
           "spiegazione": "These are not allergens present: they are possible presences that "
                          "depend on the brand or the actual recipe and must be checked on the "
                          "label or the recipe. An allergen not listed under «Allergens present» "
                          "is not a guarantee of absence: ask the staff.",
           "possibile": "possible",
           "non_completa": "This section is not a complete check of the dish: the allergens are "
                           "declared by the restaurant.",
           "manuali": "Dishes whose allergens were entered by hand by the restaurant have not "
                      "been analysed and do not appear in this section."},
    "es": {"titolo": "Por verificar", "sottotitolo": "Posible presencia, no confirmada",
           "spiegazione": "Estos no son alérgenos presentes: son posibles presencias que dependen "
                          "de la marca o de la receta efectiva y deben comprobarse en la etiqueta o "
                          "en la receta. Un alérgeno que no aparece entre los «Alérgenos "
                          "presentes» no es una garantía de ausencia: preguntar al personal.",
           "possibile": "posible",
           "non_completa": "Esta sección no es una verificación completa del plato: los alérgenos "
                           "los declara el restaurante.",
           "manuali": "Los platos con alérgenos introducidos a mano por el restaurante no se han "
                      "analizado y no aparecen en esta sección."},
}


def _lingua_carta(d):
    lingua = (d.get("lingua") or "it")
    return lingua if lingua in ("it", "en", "es") else "it"


def _da_verificare_html(d):
    righe = d.get("da_verificare") or []
    if not righe:
        return ""
    t = DA_VERIFICARE_TESTI[_lingua_carta(d)]
    voci = "".join(f'<li>{_esc(nome)} — {t["possibile"]}: {_esc(", ".join(allerg))}</li>'
                   for nome, allerg in righe)
    coda = t["non_completa"] + (" " + t["manuali"] if d.get("allergeni_manuali") else "")
    return (f'<div class="foot-verifica" role="note" style="margin-top:22px;padding:12px 14px;'
            f'border:1.5px dashed currentColor;border-radius:8px;font-size:11px;line-height:1.55;'
            f'font-style:italic;opacity:.9;text-transform:none;letter-spacing:0;text-align:left">'
            f'<div style="font-style:normal;font-size:11.5px;letter-spacing:.04em">'
            f'<span aria-hidden="true" style="display:inline-block;width:1.5em;height:1.5em;'
            f'line-height:1.5em;text-align:center;border:1px dashed currentColor;border-radius:50%;'
            f'margin-right:7px">?</span>{_esc(t["titolo"])} — {_esc(t["sottotitolo"])}</div>'
            f'<div style="margin-top:6px">{_esc(t["spiegazione"])}</div>'
            f'<ul style="margin:6px 0 0 18px;padding:0">{voci}</ul>'
            f'<div style="margin-top:6px">{_esc(coda)}</div>'
            f'</div><!--/verifica-->')


def _legenda_html(d):
    leg = " · ".join(f'<b>{i}</b> {_esc(t)}' for i, t in d.get("legenda", []))
    if not leg:
        return _da_verificare_html(d)
    etichetta, nota = LEGENDA_TESTI[_lingua_carta(d)]
    return (f'<div class="foot"><span class="foot-lab">{_esc(etichetta)}</span>{leg}'
            f'<div class="foot-note">{_esc(nota)}</div></div>') + _da_verificare_html(d)


# Revisore 19/12, quarto giro. (1) Menu preesistenti: l'avviso va anche al CLIENTE, sulla carta
# pubblica: frase breve, visibile (in alto, prima dei piatti), non allarmistica. Non sostituisce
# la legenda dei presenti né la distinzione certi/possibili, che restano. (2) Le voci salvate
# senza analisi (es. con /salva) sono riconoscibili voce per voce come «allergeni non analizzati».
AVVISO_CARTA_TESTI = {
    "it": {"avviso": "Le informazioni sugli allergeni di questa carta potrebbero non essere "
                     "aggiornate. Per informazioni complete, chiedi al personale prima di ordinare.",
           "segno": "allergeni non analizzati",
           "spiega_segno": "I piatti segnati «allergeni non analizzati» non sono passati "
                           "dall'analisi degli ingredienti.",
           "segno_dedotta": "allergeni dedotti dal nome",
           "insufficienti": "Per i piatti segnati «allergeni non analizzati» le informazioni "
                            "disponibili non bastano per indicare gli allergeni.",
           "dedotte": "Per i piatti segnati «allergeni dedotti dal nome» gli allergeni sono "
                      "ricavati solo dal nome del piatto: questa deduzione può essere incompleta. "
                      "Per una valutazione più attendibile servono gli ingredienti effettivi.",
           "chiusura": "Per informazioni complete, chiedi al personale prima di ordinare.",
           "segno_in_verifica": "allergeni in verifica: chiedere al personale",
           "in_verifica": "Per i piatti segnati «allergeni in verifica» il ristoratore non ha "
                          "ancora confermato gli allergeni."},
    "en": {"avviso": "The allergen information on this menu may not be up to date. "
                     "For complete information, ask the staff before ordering.",
           "segno": "allergens not analysed",
           "spiega_segno": "Dishes marked «allergens not analysed» have not gone through the "
                           "ingredient analysis.",
           "segno_dedotta": "allergens inferred from the name",
           "insufficienti": "For dishes marked «allergens not analysed», the available "
                            "information is not enough to identify the allergens.",
           "dedotte": "For dishes marked «allergens inferred from the name», the allergens are "
                      "inferred only from the name of the dish: this inference may be incomplete. "
                      "A more reliable assessment requires the actual ingredients.",
           "chiusura": "For complete information, ask the staff before ordering.",
           "segno_in_verifica": "allergens being checked: ask the staff",
           "in_verifica": "For dishes marked «allergens being checked», the restaurant has not "
                          "confirmed the allergens yet."},
    "es": {"avviso": "La información sobre alérgenos de esta carta podría no estar actualizada. "
                     "Para información completa, pregunta al personal antes de pedir.",
           "segno": "alérgenos no analizados",
           "spiega_segno": "Los platos marcados «alérgenos no analizados» no han pasado por el "
                           "análisis de ingredientes.",
           "segno_dedotta": "alérgenos deducidos del nombre",
           "insufficienti": "Para los platos marcados «alérgenos no analizados», la información "
                            "disponible no basta para indicar los alérgenos.",
           "dedotte": "Para los platos marcados «alérgenos deducidos del nombre», los alérgenos "
                      "se deducen solo del nombre del plato: esta deducción puede ser incompleta. "
                      "Para una valoración más fiable hacen falta los ingredientes efectivos.",
           "chiusura": "Para información completa, pregunta al personal antes de pedir.",
           "segno_in_verifica": "alérgenos en verificación: preguntar al personal",
           "in_verifica": "Para los platos marcados «alérgenos en verificación», el restaurante "
                          "todavía no ha confirmado los alérgenos."},
}


def voce_non_analizzata(v):
    """Voce che non è passata dall'analisi di questa versione: manca `allergeni_fonte` (menu
    salvato prima del 19/12, o voce scritta con /salva senza ricalcolo)."""
    return isinstance(v, dict) and "allergeni_fonte" not in v


# Revisore 19/12 notte: la resa distingue tre casi, perché non sono lo stesso problema.
#  - menu PREESISTENTE (voce salvata prima del 19/12: né fonte né stato): frase di #797
#    «potrebbero non essere aggiornate» (è davvero un problema di aggiornamento);
#  - INFORMAZIONI INSUFFICIENTI (voce che questa versione ha segnato «non_analizzata»): non è un
#    problema di aggiornamento, mai la frase di #797;
#  - DEDOTTA DAL NOME: segno accanto alla voce + frase che dice che la deduzione può essere
#    incompleta e che servono gli ingredienti effettivi.
# Caso misto: le frasi pertinenti una dopo l'altra, la chiusura «chiedi al personale» una volta.
def voce_di_prima(v):
    """Voce salvata prima del 19/12: niente `allergeni_fonte` e niente `allergeni_stato`."""
    return isinstance(v, dict) and "allergeni_fonte" not in v and "allergeni_stato" not in v


def voce_dedotta_dal_nome(v):
    return isinstance(v, dict) and v.get("allergeni_stato") == "dedotta_dal_nome"


def casi_avviso_allergeni(voci):
    voci = [v for v in voci or [] if isinstance(v, dict)]
    return {"preesistente": any(voce_di_prima(v) for v in voci),
            "insufficienti": any(voce_non_analizzata(v) and not voce_di_prima(v) for v in voci),
            "dedotte": any(voce_dedotta_dal_nome(v) for v in voci)}


def valore_header_avviso(casi):
    """X-Matter-Avviso-Allergeni: un solo valore. «menu-preesistente» (come #797, lo leggono
    matter.js e chat-nuovo.html) ha la precedenza; «informazioni-insufficienti» per voci non
    analizzate o dedotte dal nome di un menu di questa versione; None se non serve avviso."""
    if casi.get("preesistente"):
        return "menu-preesistente"
    if casi.get("insufficienti") or casi.get("dedotte"):
        return "informazioni-insufficienti"
    return None


def testo_avviso_allergeni(casi, lingua, spiega_segno=True):
    t = AVVISO_CARTA_TESTI[lingua if lingua in AVVISO_CARTA_TESTI else "it"]
    parti = []
    if casi.get("preesistente"):
        parti.append(t["avviso"])                 # frase di #797, già con la chiusura
        if spiega_segno:
            parti.append(t["spiega_segno"])
    elif casi.get("insufficienti"):
        parti.append(t["insufficienti"])
    if casi.get("dedotte"):
        parti.append(t["dedotte"])
    if casi.get("in_verifica"):                   # PR onesta-utente: piatti non confermati
        parti.append(t["in_verifica"])
    if parti and not casi.get("preesistente"):
        parti.append(t["chiusura"])
    return " ".join(parti)


def _avviso_carta_html(d):
    casi = {"preesistente": d.get("avviso_preesistente"),
            "insufficienti": d.get("avviso_informazioni_insufficienti"),
            "dedotte": d.get("avviso_dedotte_dal_nome"),
            "in_verifica": d.get("avviso_in_verifica")}
    testo = testo_avviso_allergeni(casi, _lingua_carta(d), bool(d.get("segna_non_analizzate")))
    if not testo:
        return ""
    return (f'<div class="avviso-allergeni" role="note" style="margin:0 0 28px;padding:10px 14px;'
            f'border:1px solid currentColor;border-radius:8px;font-size:12.5px;line-height:1.5;'
            f'font-style:normal;font-weight:400;text-transform:none;letter-spacing:0;'
            f'text-align:left;opacity:.85">{_esc(testo)}</div>')


def voce_in_verifica(v):
    """Voce che il ristoratore non ha confermato (menu_builder.voci_per_il_pubblico): sulla carta
    pubblica niente numeri, niente bollini, solo «allergeni in verifica: chiedere al personale»."""
    return isinstance(v, dict) and bool(v.get("allergeni_in_verifica"))


def _segno_voce(v, d):
    t = AVVISO_CARTA_TESTI[_lingua_carta(d)]
    if voce_in_verifica(v):
        # va a capo se serve: su un telefono stretto la frase intera non deve allargare la pagina
        return (f' <span class="in-verifica" style="font-family:inherit;font-size:11px;'
                f'font-weight:400;font-style:italic;text-transform:none;letter-spacing:0;'
                f'white-space:normal;opacity:.85">({_esc(t["segno_in_verifica"])})</span>')
    if d.get("segna_non_analizzate") and voce_non_analizzata(v):
        classe, segno = "non-analizzata", t["segno"]
    elif d.get("segna_dedotte_dal_nome") and voce_dedotta_dal_nome(v):
        classe, segno = "dedotta-dal-nome", t["segno_dedotta"]
    else:
        return ""
    return (f' <span class="{classe}" style="font-family:inherit;font-size:11px;'
            f'font-weight:400;font-style:italic;text-transform:none;letter-spacing:0;'
            f'white-space:nowrap;opacity:.8">({_esc(segno)})</span>')


# ============================================================
# Coppie font curate (token identità). Ogni impianto ha una coppia di default;
# l'utente può sceglierne un'altra e la carta si rifà il carattere.
# Font serviti dal nostro server (criterio di lancio C6: nessuna richiesta a Google prima
# del consenso). Ogni CSS in static/fonts/carta/ dichiara gli stessi pesi che prima si
# chiedevano a Google Fonts per quella coppia.
# ============================================================
_LINK_CLASSICA = "/static/fonts/carta/classica.css"
_LINK_GRAZIA = "/static/fonts/carta/grazia.css"
_LINK_MODERNA = "/static/fonts/carta/moderna.css"
_LINK_ESPRESSIVA = "/static/fonts/carta/espressiva.css"
_LINK_OSTERIA = "/static/fonts/carta/osteria.css"
_LINK_GRIGLIA = "/static/fonts/carta/griglia.css"
_LINK_SPACEMONO = "/static/fonts/carta/spacemono.css"

# preset -> (css dei font, font display, font testo)
_FONT_PRESETS = {
    "classica":   (_LINK_CLASSICA,   "'Fraunces',Georgia,serif",        "'Hanken Grotesk',system-ui,sans-serif"),
    "grazia":     (_LINK_GRAZIA,     "'Playfair Display',Georgia,serif", "'Inter',system-ui,sans-serif"),
    "moderna":    (_LINK_MODERNA,    "'Space Grotesk',system-ui,sans-serif", "'Inter',system-ui,sans-serif"),
    "espressiva": (_LINK_ESPRESSIVA, "'Instrument Serif',serif",        "'Hanken Grotesk',system-ui,sans-serif"),
}
# default per impianto (preset per nome, oppure tripletta custom)
_FONT_DEFAULT = {
    "essenziale": "moderna",
    "osteria":    (_LINK_OSTERIA, "'Fraunces',Georgia,serif", "'Fraunces',Georgia,serif"),
    "rivista":    "classica",
    "griglia":    (_LINK_GRIGLIA, "'Archivo',system-ui,sans-serif", "'Archivo',system-ui,sans-serif"),
    "scena":      "espressiva",
}


def _fonts(d, tmpl):
    """(link, font_display, font_text) dalla coppia scelta, o dal default dell'impianto."""
    fid = (d.get("font") or "").strip().lower()
    if fid in _FONT_PRESETS:
        return _FONT_PRESETS[fid]
    dflt = _FONT_DEFAULT.get(tmpl, "classica")
    return _FONT_PRESETS[dflt] if isinstance(dflt, str) else dflt


# ============================================================
# ESSENZIALE — grotesk moderno, struttura a due colonne, aria
# ============================================================
def _essenziale(d):
    acc = _valid_hex(d.get("accent")) or "#9E4D1C"
    flink, fdisp, ftext = _fonts(d, "essenziale")
    sez_html = ""
    for nome_sez, voci in d.get("sezioni", []):
        righe = ""
        for v in voci:
            diet = _diet_txt(v.get("dieta"))
            pz = _esc(v.get("prezzo", ""))
            righe += f'''
            <div class="v">
              <div class="v-top">
                <span class="v-nome">{_esc(v.get("nome",""))}{_allnum(v.get("allergeni"))}{_segno_voce(v, d)}</span>
                {f'<span class="v-prezzo">{pz}</span>' if pz else ''}
              </div>
              {f'<div class="v-desc">{_esc(v.get("descrizione",""))}</div>' if v.get("descrizione") else ''}
              {f'<div class="v-diet">{_esc(diet)}</div>' if diet else ''}
            </div>'''
        lab = _esc(nome_sez) if (nome_sez or "").strip() else ""
        sez_html += f'''
        <section class="sez">
          <div class="sez-lab">{lab}</div>
          <div class="sez-voci">{righe}</div>
        </section>'''
    legenda_html = _legenda_html(d)
    logo_html = f'<img class="logo" src="{_esc(d.get("logo"))}" alt="">' if d.get("logo") else ""
    note_html = f'<div class="note">{_esc(d.get("note"))}</div>' if d.get("note") else ""
    foot_txt = _esc(d.get("footer")) if d.get("footer") else "Creato con Matter"
    return f'''<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{_esc(d.get("titolo","Menu"))}</title>
<link href="{flink}" rel="stylesheet">
<style>
  @page {{ size:A4; margin:16mm; }}
  :root{{ --bg:#FBFAF7; --ink:#15110D; --mut:#6B655C; --acc:{acc}; --line:#E7E2D8; --f-display:{fdisp}; --f-text:{ftext}; }}
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:var(--bg);color:var(--ink);font-family:var(--f-text);
        -webkit-font-smoothing:antialiased;padding:56px 48px 40px}}
  .wrap{{max-width:680px;margin:0 auto}}
  .masthead{{margin-bottom:48px}}
  .logo{{max-height:72px;max-width:200px;object-fit:contain;display:block;margin-bottom:18px}}
  .mast-kick{{font-family:var(--f-display);font-size:12px;letter-spacing:.32em;text-transform:uppercase;color:var(--acc);font-weight:600}}
  .mast-tit{{font-family:var(--f-display);font-weight:700;font-size:48px;line-height:1.0;letter-spacing:-.02em;margin-top:12px}}
  .sez{{display:grid;grid-template-columns:140px 1fr;gap:26px;padding:28px 0;border-top:1px solid var(--line)}}
  .sez:first-of-type{{border-top:2px solid var(--ink)}}
  .sez-lab{{font-family:var(--f-display);font-weight:600;font-size:13px;letter-spacing:.14em;text-transform:uppercase;color:var(--acc);padding-top:4px}}
  .v{{margin-bottom:20px}} .v:last-child{{margin-bottom:0}}
  .v-top{{display:flex;justify-content:space-between;align-items:baseline;gap:16px}}
  .v-nome{{font-family:var(--f-display);font-weight:600;font-size:17px;letter-spacing:-.01em}}
  .v-prezzo{{font-family:var(--f-display);font-weight:600;font-size:17px;color:var(--acc);white-space:nowrap}}
  .v-desc{{font-size:13.5px;line-height:1.5;color:var(--mut);margin-top:5px;max-width:46ch}}
  .v-diet{{font-size:10.5px;letter-spacing:.08em;text-transform:uppercase;color:var(--mut);opacity:.75;margin-top:6px}}
  sup.al{{font-size:9px;color:var(--mut);font-weight:500;margin-left:2px;top:-.6em}}
  .note{{margin-top:30px;font-size:12.5px;line-height:1.5;color:var(--mut)}}
  .foot{{margin-top:36px;padding-top:16px;border-top:1px solid var(--line);font-size:11px;line-height:1.6;color:var(--mut)}}
  .foot b{{color:var(--ink)}}
  .foot-lab{{font-family:var(--f-display);font-weight:600;letter-spacing:.14em;text-transform:uppercase;font-size:10px;color:var(--acc);display:block;margin-bottom:5px}}
  .foot-note{{margin-top:6px;opacity:.75}}
  .credit{{margin-top:22px;font-size:10.5px;letter-spacing:.1em;text-transform:uppercase;color:var(--mut);opacity:.5}}
  @media print{{ body{{padding:0}} }}
</style></head><body><div class="wrap">
  <div class="masthead">{logo_html}
    {f'<div class="mast-kick">{_esc(d.get("locale"))}</div>' if d.get("locale") else ''}
    <h1 class="mast-tit">{_esc(d.get("titolo","Menu"))}</h1>
  </div>
  {_avviso_carta_html(d)}
  {sez_html}
  {note_html}
  {legenda_html}
  <div class="credit">{foot_txt}</div>
</div></body></html>'''


# ============================================================
# OSTERIA — serif caldo ad alto contrasto, masthead centrato, filetti
# ============================================================
def _osteria(d):
    acc = _valid_hex(d.get("accent")) or "#7A2E2E"
    flink, fdisp, ftext = _fonts(d, "osteria")
    sez_html = ""
    for nome_sez, voci in d.get("sezioni", []):
        righe = ""
        for v in voci:
            diet = _diet_txt(v.get("dieta"))
            pz = _esc(v.get("prezzo", ""))
            righe += f'''
            <div class="v">
              <div class="v-top">
                <span class="v-nome">{_esc(v.get("nome",""))}{_allnum(v.get("allergeni"))}{_segno_voce(v, d)}</span>
                <span class="v-dot"></span>
                {f'<span class="v-prezzo">{pz}</span>' if pz else ''}
              </div>
              {f'<div class="v-desc">{_esc(v.get("descrizione",""))}</div>' if v.get("descrizione") else ''}
              {f'<div class="v-diet">{_esc(diet)}</div>' if diet else ''}
            </div>'''
        lab = _esc(nome_sez) if (nome_sez or "").strip() else ""
        sez_html += f'''
        <section class="sez">
          {f'<div class="sez-lab"><span>{lab}</span></div>' if lab else ''}
          {righe}
        </section>'''
    legenda_html = _legenda_html(d)
    logo_html = f'<img class="logo" src="{_esc(d.get("logo"))}" alt="">' if d.get("logo") else ""
    note_html = f'<div class="note">{_esc(d.get("note"))}</div>' if d.get("note") else ""
    foot_txt = _esc(d.get("footer")) if d.get("footer") else "Creato con Matter"
    return f'''<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{_esc(d.get("titolo","Menu"))}</title>
<link href="{flink}" rel="stylesheet">
<style>
  @page {{ size:A4; margin:16mm; }}
  :root{{ --bg:#F6F1E7; --ink:#241C14; --mut:#73685A; --acc:{acc}; --line:#D9CDB8; --f-display:{fdisp}; --f-text:{ftext}; }}
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:var(--bg);color:var(--ink);font-family:var(--f-text);
        -webkit-font-smoothing:antialiased;padding:52px 48px 40px}}
  .wrap{{max-width:660px;margin:0 auto}}
  .masthead{{text-align:center;margin-bottom:44px}}
  .logo{{max-height:76px;max-width:200px;object-fit:contain;margin:0 auto 16px;display:block}}
  .mast-tit{{font-family:var(--f-display);font-weight:600;font-size:44px;line-height:1.05;letter-spacing:-.01em}}
  .mast-rule{{width:54px;height:1.5px;background:var(--acc);margin:16px auto 12px}}
  .mast-loc{{font-size:13px;letter-spacing:.28em;text-transform:uppercase;color:var(--mut)}}
  .sez{{margin-bottom:32px}}
  .sez-lab{{text-align:center;font-size:14px;letter-spacing:.24em;text-transform:uppercase;color:var(--acc);
            margin-bottom:20px;position:relative}}
  .sez-lab span{{background:var(--bg);padding:0 16px;position:relative;z-index:1}}
  .sez-lab:before{{content:"";position:absolute;left:0;right:0;top:50%;height:1px;background:var(--line)}}
  .v{{margin-bottom:18px}}
  .v-top{{display:flex;align-items:baseline}}
  .v-nome{{font-weight:600;font-size:18px}}
  .v-dot{{flex:1;border-bottom:1px dotted var(--line);margin:0 10px;transform:translateY(-4px)}}
  .v-prezzo{{font-weight:500;font-size:18px;color:var(--acc);white-space:nowrap}}
  .v-desc{{font-style:italic;font-size:14px;line-height:1.5;color:var(--mut);margin-top:4px;max-width:56ch}}
  .v-diet{{font-style:normal;font-size:10.5px;letter-spacing:.1em;text-transform:uppercase;color:var(--mut);opacity:.75;margin-top:6px}}
  sup.al{{font-size:10px;color:var(--mut);font-weight:400;margin-left:2px;font-style:normal;top:-.7em}}
  .note{{margin-top:28px;font-size:13px;line-height:1.5;color:var(--mut);text-align:center;font-style:italic}}
  .foot{{margin-top:34px;padding-top:16px;border-top:1px solid var(--line);font-size:11.5px;line-height:1.6;color:var(--mut);text-align:center}}
  .foot b{{color:var(--ink)}}
  .foot-lab{{letter-spacing:.2em;text-transform:uppercase;font-size:11px;color:var(--acc);display:block;margin-bottom:6px}}
  .foot-note{{margin-top:6px;opacity:.8}}
  .credit{{margin-top:20px;font-size:10.5px;letter-spacing:.14em;text-transform:uppercase;color:var(--mut);opacity:.5;text-align:center}}
  @media print{{ body{{padding:0}} }}
</style></head><body><div class="wrap">
  <div class="masthead">{logo_html}
    <h1 class="mast-tit">{_esc(d.get("titolo","Menu"))}</h1>
    <div class="mast-rule"></div>
    {f'<div class="mast-loc">{_esc(d.get("locale"))}</div>' if d.get("locale") else ''}
  </div>
  {_avviso_carta_html(d)}
  {sez_html}
  {note_html}
  {legenda_html}
  <div class="credit">{foot_txt}</div>
</div></body></html>'''


# ============================================================
# Token identità del locale -> palette risolta (base template + variante + override accento)
# ============================================================
_PALETTE = {
    "rivista": {
        "chiaro": dict(bg="#FBFAF6", ink="#211C19", mut="#7c7265", line="#e3dbcb", acc="#7E2B33"),
        "scuro":  dict(bg="#1C1613", ink="#EFE7DB", mut="#a89a8a", line="#3a2f27", acc="#D98A96"),
    },
    "griglia": {
        "chiaro": dict(bg="#F6F6F3", ink="#17181A", mut="#6a6c70", line="#dcdcd6", acc="#2440C0"),
        "scuro":  dict(bg="#161719", ink="#ECECE8", mut="#9a9ca2", line="#34363a", acc="#8AA0FF"),
    },
    "scena": {
        "chiaro": dict(bg="#F4F1EA", ink="#1A1A17", mut="#726a5e", line="#ddd6c7", acc="#0E5A4F"),
        "scuro":  dict(bg="#201A24", ink="#EEE6DC", mut="#a79db0", line="#473c4e", acc="#CF6E7E"),
    },
}


def _carta_pal(tmpl, variante, accent_in):
    scuro = (variante or "").strip().lower() in ("scuro", "dark", "notte", "sera")
    p = dict(_PALETTE[tmpl]["scuro" if scuro else "chiaro"])
    acc_over = _valid_hex(accent_in)
    if acc_over:
        p["acc"] = acc_over
    return p, scuro


_ROMAN = ["", "I", "II", "III", "IV", "V", "VI", "VII", "VIII", "IX", "X", "XI", "XII"]


# ============================================================
# RIVISTA — editoriale: serif contemporaneo, numeri di portata, doppio filetto
# ============================================================
def _rivista(d):
    p, scuro = _carta_pal("rivista", d.get("variante"), d.get("accent"))
    flink, fdisp, ftext = _fonts(d, "rivista")
    sez_html = ""
    for i, (nome_sez, voci) in enumerate(d.get("sezioni", [])):
        righe = ""
        for v in voci:
            diet = _diet_txt(v.get("dieta"))
            pz = _esc(v.get("prezzo", ""))
            righe += f'''
            <div class="it">
              <div class="it-l">
                <div class="nm">{_esc(v.get("nome",""))}{_allnum(v.get("allergeni"))}{_segno_voce(v, d)}</div>
                {f'<div class="ds">{_esc(v.get("descrizione",""))}</div>' if v.get("descrizione") else ''}
                {f'<div class="dt">{_esc(diet)}</div>' if diet else ''}
              </div>
              {f'<div class="pr">{pz}</div>' if pz else ''}
            </div>'''
        lab = _esc(nome_sez) if (nome_sez or "").strip() else ""
        fol = _ROMAN[i + 1] if (i + 1) < len(_ROMAN) else str(i + 1)
        sez_html += f'''
        <section class="sz">
          <div class="sz-h"><span class="fol">{fol}</span><h2>{lab}</h2><span class="hr"></span></div>
          {righe}
        </section>'''
    legenda_html = _legenda_html(d)
    logo_html = f'<img class="logo" src="{_esc(d.get("logo"))}" alt="">' if d.get("logo") else ""
    note_html = f'<div class="note">{_esc(d.get("note"))}</div>' if d.get("note") else ""
    foot_txt = _esc(d.get("footer")) if d.get("footer") else "Creato con Matter"
    return f'''<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{_esc(d.get("titolo","Menu"))}</title>
<link href="{flink}" rel="stylesheet">
<style>
  @page {{ size:A4; margin:16mm; }}
  :root{{ --bg:{p['bg']}; --ink:{p['ink']}; --mut:{p['mut']}; --acc:{p['acc']}; --line:{p['line']}; --f-display:{fdisp}; --f-text:{ftext}; }}
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:var(--bg);color:var(--ink);font-family:var(--f-text);
        -webkit-font-smoothing:antialiased;padding:56px 52px 44px}}
  .wrap{{max-width:660px;margin:0 auto}}
  .masthead{{margin-bottom:44px}}
  .logo{{max-height:70px;max-width:200px;object-fit:contain;display:block;margin-bottom:16px}}
  .nome-l{{font-family:var(--f-display);font-style:italic;font-size:17px;color:var(--acc)}}
  .mast-tit{{font-family:var(--f-display);font-weight:420;font-size:52px;line-height:.98;letter-spacing:-.012em;margin-top:6px}}
  .rule2{{margin-top:20px;border-top:2px solid var(--ink);border-bottom:1px solid var(--line);height:4px}}
  .sz{{margin-bottom:40px}}
  .sz-h{{display:flex;align-items:baseline;gap:13px;margin-bottom:20px}}
  .fol{{font-family:var(--f-display);font-style:italic;font-size:17px;color:var(--acc);min-width:22px}}
  .sz-h h2{{font-family:var(--f-display);font-style:italic;font-weight:420;font-size:22px}}
  .sz-h .hr{{flex:1;height:1px;background:var(--line);transform:translateY(-5px)}}
  .it{{display:flex;gap:22px;align-items:baseline;margin-bottom:22px}}
  .it:last-child{{margin-bottom:0}}
  .it-l{{flex:1}}
  .nm{{font-weight:600;font-size:16px;letter-spacing:.004em}}
  .ds{{font-size:13.5px;line-height:1.6;color:var(--mut);margin-top:5px;max-width:52ch}}
  .dt{{font-size:10px;letter-spacing:.09em;text-transform:uppercase;color:var(--mut);opacity:.8;margin-top:7px}}
  .pr{{font-family:var(--f-display);font-size:21px;color:var(--acc);white-space:nowrap}}
  sup.al{{font-size:9px;color:var(--acc);font-weight:600;margin-left:2px;top:-.7em}}
  .note{{margin-top:28px;font-size:13px;line-height:1.55;color:var(--mut)}}
  .foot{{margin-top:44px;padding-top:18px;border-top:1px solid var(--line);font-size:11px;line-height:1.75;color:var(--mut)}}
  .foot b{{color:var(--ink)}}
  .foot-lab{{font-family:var(--f-display);font-style:italic;font-size:13px;color:var(--acc);margin-right:10px;text-transform:none;letter-spacing:0;display:inline}}
  .foot-note{{margin-top:6px;opacity:.85}}
  .credit{{margin-top:14px;font-size:9.5px;letter-spacing:.22em;text-transform:uppercase;color:var(--mut);opacity:.6}}
  @media print{{ body{{padding:0}} }}
</style></head><body><div class="wrap">
  <div class="masthead">{logo_html}
    {f'<div class="nome-l">{_esc(d.get("locale"))}</div>' if d.get("locale") else ''}
    <h1 class="mast-tit">{_esc(d.get("titolo","Menu"))}</h1>
    <div class="rule2"></div>
  </div>
  {_avviso_carta_html(d)}
  {sez_html}
  {note_html}
  {legenda_html}
  <div class="credit">{foot_txt}</div>
</div></body></html>'''


# ============================================================
# GRIGLIA — svizzero: grotesque, griglia a due colonne con filetto, numerali mono
# ============================================================
def _griglia(d):
    p, scuro = _carta_pal("griglia", d.get("variante"), d.get("accent"))
    flink, fdisp, ftext = _fonts(d, "griglia")
    sez_html = ""
    for nome_sez, voci in d.get("sezioni", []):
        righe = ""
        for v in voci:
            diet = _diet_txt(v.get("dieta"))
            pz = _esc(v.get("prezzo", ""))
            desc = _esc(v.get("descrizione", "")) if v.get("descrizione") else ""
            dt = f' <span class="dt">— {_esc(diet)}</span>' if diet else ""
            ds_html = f'<div class="ds">{desc}{dt}</div>' if (desc or dt) else ""
            righe += f'''
              <div class="it">
                <div class="nm">{_esc(v.get("nome",""))}{_allnum(v.get("allergeni"))}{_segno_voce(v, d)}</div>
                {f'<div class="pr">{pz}</div>' if pz else '<div class="pr"></div>'}
                {ds_html}
              </div>'''
        lab = _esc(nome_sez) if (nome_sez or "").strip() else ""
        sez_html += f'''
        <section class="sz">
          <div class="col-l"><span class="tab"></span><span class="lab">{lab}</span></div>
          <div class="col-r">{righe}</div>
        </section>'''
    legenda_html = _legenda_html(d)
    logo_html = f'<img class="logo" src="{_esc(d.get("logo"))}" alt="">' if d.get("logo") else ""
    note_html = f'<div class="note">{_esc(d.get("note"))}</div>' if d.get("note") else ""
    foot_txt = _esc(d.get("footer")) if d.get("footer") else "Creato con Matter"
    return f'''<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{_esc(d.get("titolo","Menu"))}</title>
<link href="{flink}" rel="stylesheet"><link href="{_LINK_SPACEMONO}" rel="stylesheet">
<style>
  @page {{ size:A4; margin:16mm; }}
  :root{{ --bg:{p['bg']}; --ink:{p['ink']}; --mut:{p['mut']}; --acc:{p['acc']}; --line:{p['line']}; --f-display:{fdisp}; --f-text:{ftext}; }}
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:var(--bg);color:var(--ink);font-family:var(--f-text);
        -webkit-font-smoothing:antialiased;padding:52px 50px 40px}}
  .wrap{{max-width:680px;margin:0 auto}}
  .masthead{{display:flex;justify-content:space-between;align-items:flex-end;border-bottom:2px solid var(--ink);padding-bottom:15px;margin-bottom:40px}}
  .logo{{max-height:60px;max-width:180px;object-fit:contain;display:block;margin-bottom:10px}}
  .mast-kick{{font-family:'Space Mono',monospace;font-size:11px;letter-spacing:.12em;text-transform:uppercase;color:var(--acc)}}
  .mast-tit{{font-family:var(--f-display);font-weight:700;font-size:40px;line-height:.92;letter-spacing:-.035em;margin-top:9px}}
  .mast-meta{{font-family:'Space Mono',monospace;font-size:10px;color:var(--mut);text-align:right;line-height:1.6;text-transform:uppercase;letter-spacing:.05em}}
  .sz{{display:grid;grid-template-columns:148px 1fr;gap:0;margin-bottom:30px}}
  .col-l{{padding-top:3px}}
  .col-l .tab{{display:inline-block;width:20px;height:7px;background:var(--acc);margin-bottom:9px}}
  .col-l .lab{{display:block;font-weight:700;font-size:12px;letter-spacing:.16em;text-transform:uppercase}}
  .col-r{{border-left:1px solid var(--line);padding-left:26px}}
  .it{{display:grid;grid-template-columns:1fr auto;gap:2px 16px;padding-bottom:16px;margin-bottom:16px;border-bottom:1px solid var(--line)}}
  .it:last-child{{border-bottom:0;margin-bottom:0;padding-bottom:0}}
  .nm{{font-weight:600;font-size:15px;grid-column:1}}
  .pr{{font-family:'Space Mono',monospace;font-weight:700;font-size:14.5px;color:var(--acc);grid-column:2;text-align:right}}
  .ds{{grid-column:1/-1;font-size:12.5px;line-height:1.55;color:var(--mut);margin-top:3px;max-width:56ch}}
  .dt{{color:var(--mut);opacity:.75;text-transform:uppercase;font-size:10px;letter-spacing:.06em}}
  sup.al{{font-family:'Space Mono',monospace;font-size:9px;color:var(--acc);font-weight:700;margin-left:3px;top:-.6em}}
  .note{{margin-top:26px;font-size:12.5px;line-height:1.55;color:var(--mut);max-width:60ch}}
  .foot{{margin-top:18px;padding-top:15px;border-top:2px solid var(--ink);font-family:'Space Mono',monospace;font-size:10px;line-height:1.8;color:var(--mut);text-transform:uppercase;letter-spacing:.04em}}
  .foot b{{color:var(--ink)}}
  .foot-lab{{color:var(--acc);margin-right:10px;display:inline;letter-spacing:.04em}}
  .foot-note{{margin-top:5px}}
  .credit{{margin-top:11px;font-family:'Space Mono',monospace;font-size:9px;letter-spacing:.1em;color:var(--mut);opacity:.7;text-transform:uppercase}}
  @media print{{ body{{padding:0}} }}
</style></head><body><div class="wrap">
  <div class="masthead">
    <div>{logo_html}{f'<div class="mast-kick">{_esc(d.get("locale"))}</div>' if d.get("locale") else ''}<h1 class="mast-tit">{_esc(d.get("titolo","Menu"))}</h1></div>
    <div class="mast-meta">Carta</div>
  </div>
  {_avviso_carta_html(d)}
  {sez_html}
  {note_html}
  {legenda_html}
  <div class="credit">{foot_txt}</div>
</div></body></html>'''


# ============================================================
# SCENA — display espressivo (Instrument Serif), aria drammatica, leader puntinati
# ============================================================
def _scena(d):
    p, scuro = _carta_pal("scena", d.get("variante"), d.get("accent"))
    flink, fdisp, ftext = _fonts(d, "scena")
    tit = _esc(d.get("titolo", "Menu"))
    parts = tit.split(" ")
    if len(parts) > 1:
        last = parts.pop()
        tit_html = " ".join(parts) + f' <em>{last}</em>'
    else:
        tit_html = tit
    sez_html = ""
    for nome_sez, voci in d.get("sezioni", []):
        righe = ""
        for v in voci:
            diet = _diet_txt(v.get("dieta"))
            pz = _esc(v.get("prezzo", ""))
            righe += f'''
            <div class="it">
              <div class="it-top"><span class="nm">{_esc(v.get("nome",""))}{_allnum(v.get("allergeni"))}{_segno_voce(v, d)}</span><span class="lead"></span>{f'<span class="pr">{pz}</span>' if pz else ''}</div>
              {f'<div class="ds">{_esc(v.get("descrizione",""))}</div>' if v.get("descrizione") else ''}
              {f'<div class="dt">{_esc(diet)}</div>' if diet else ''}
            </div>'''
        lab = _esc(nome_sez) if (nome_sez or "").strip() else ""
        sez_html += f'''
        <section class="sz">
          <h2 class="sz-t">{lab}<span class="sz-r"></span></h2>
          {righe}
        </section>'''
    legenda_html = _legenda_html(d)
    logo_html = f'<img class="logo" src="{_esc(d.get("logo"))}" alt="">' if d.get("logo") else ""
    note_html = f'<div class="note">{_esc(d.get("note"))}</div>' if d.get("note") else ""
    foot_txt = _esc(d.get("footer")) if d.get("footer") else "Creato con Matter"
    return f'''<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{_esc(d.get("titolo","Menu"))}</title>
<link href="{flink}" rel="stylesheet">
<style>
  @page {{ size:A4; margin:16mm; }}
  :root{{ --bg:{p['bg']}; --ink:{p['ink']}; --mut:{p['mut']}; --acc:{p['acc']}; --line:{p['line']}; --f-display:{fdisp}; --f-text:{ftext}; }}
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:var(--bg);color:var(--ink);font-family:var(--f-text);
        -webkit-font-smoothing:antialiased;padding:60px 54px 46px}}
  .wrap{{max-width:640px;margin:0 auto}}
  .masthead{{text-align:center;margin-bottom:52px}}
  .logo{{max-height:66px;max-width:190px;object-fit:contain;margin:0 auto 14px;display:block}}
  .mast-kick{{font-family:var(--f-display);font-style:italic;font-size:17px;color:var(--acc);margin-bottom:6px}}
  .mast-tit{{font-family:var(--f-display);font-weight:400;font-size:70px;line-height:.9;letter-spacing:.004em}}
  .mast-tit em{{font-style:italic;color:var(--acc)}}
  .sz{{margin-bottom:42px}}
  .sz-t{{display:flex;align-items:center;gap:16px;font-family:var(--f-display);font-weight:400;font-size:30px;color:var(--acc);margin-bottom:20px;letter-spacing:.01em}}
  .sz-t .sz-r{{flex:1;height:1px;background:var(--acc);opacity:.35}}
  .it{{margin-bottom:24px}} .it:last-child{{margin-bottom:0}}
  .it-top{{display:flex;align-items:baseline}}
  .nm{{font-weight:600;font-size:16px}}
  .lead{{flex:1;border-bottom:1px dotted var(--line);margin:0 12px;transform:translateY(-4px)}}
  .pr{{font-family:var(--f-display);font-size:26px;color:var(--acc);white-space:nowrap}}
  .ds{{font-size:13.5px;line-height:1.6;color:var(--mut);margin-top:5px;max-width:54ch}}
  .dt{{font-size:10px;letter-spacing:.1em;text-transform:uppercase;color:var(--mut);opacity:.8;margin-top:7px}}
  sup.al{{font-size:9px;color:var(--acc);font-weight:600;margin-left:2px;top:-.7em}}
  .note{{margin-top:30px;font-size:13px;line-height:1.55;color:var(--mut);text-align:center;font-family:var(--f-display);font-style:italic}}
  .foot{{margin-top:50px;padding-top:18px;border-top:1px solid var(--line);font-size:11px;line-height:1.7;color:var(--mut);text-align:center}}
  .foot b{{color:var(--ink)}}
  .foot-lab{{display:block;letter-spacing:.2em;text-transform:uppercase;font-size:10px;color:var(--acc);margin-bottom:6px}}
  .foot-note{{margin-top:6px;opacity:.85}}
  .credit{{margin-top:18px;font-family:var(--f-display);font-style:italic;font-size:15px;color:var(--acc);opacity:.85;text-align:center}}
  @media print{{ body{{padding:0}} }}
</style></head><body><div class="wrap">
  <div class="masthead">{logo_html}
    {f'<div class="mast-kick">{_esc(d.get("locale"))}</div>' if d.get("locale") else ''}
    <h1 class="mast-tit">{tit_html}</h1>
  </div>
  {_avviso_carta_html(d)}
  {sez_html}
  {note_html}
  {legenda_html}
  <div class="credit">{foot_txt}</div>
</div></body></html>'''


# alias dei vecchi temi -> nuovi design (ogni menu esistente prende una grafica valida)
_ALIAS = {
    "essenziale": "essenziale", "minimal": "essenziale", "minimal-blueprint": "essenziale",
    "gastro-bistrot": "essenziale", "matter-verde": "essenziale",
    "osteria": "osteria", "elegante": "osteria", "enoteca-classica": "osteria",
    "rivista": "rivista", "editoriale": "rivista", "magazine": "rivista",
    "griglia": "griglia", "svizzero": "griglia", "laboratorio": "griglia", "grid": "griglia",
    "scena": "scena", "espressivo": "scena", "display": "scena",
    # il vecchio "notturno" (bar/sera) confluisce in SCENA, che è l'impianto espressivo
    "notturno": "scena", "bar": "scena", "notte": "scena", "cocktail": "scena", "scuro": "scena",
}

TEMPLATES = [
    {"id": "essenziale", "nome": "Essenziale", "descrizione": "Grotesk moderno, struttura a due colonne, molta aria"},
    {"id": "osteria", "nome": "Osteria", "descrizione": "Serif caldo ad alto contrasto, masthead centrato, classico d'autore"},
    {"id": "rivista", "nome": "Rivista", "descrizione": "Editoriale: serif contemporaneo, numeri di portata, doppio filetto"},
    {"id": "griglia", "nome": "Griglia", "descrizione": "Svizzero: grotesque, griglia a due colonne, numerali mono — preciso"},
    {"id": "scena", "nome": "Scena", "descrizione": "Display espressivo, aria drammatica, leader puntinati. Chiaro o scuro."},
]

# coppie font selezionabili (per il builder / UI)
FONT_COPPIE = [
    {"id": "classica", "nome": "Classica", "descrizione": "Fraunces + Hanken Grotesk — serif caldo contemporaneo"},
    {"id": "grazia", "nome": "Grazia", "descrizione": "Playfair Display + Inter — serif ad alto contrasto, elegante"},
    {"id": "moderna", "nome": "Moderna", "descrizione": "Space Grotesk + Inter — sans deciso, contemporaneo"},
    {"id": "espressiva", "nome": "Espressiva", "descrizione": "Instrument Serif + Hanken Grotesk — display scenografico"},
]


def render_carta(template, dati):
    """Dispatch deterministico: nome template (o alias) -> design. Fallback: essenziale."""
    scelto = _ALIAS.get((template or "").strip().lower(), "essenziale")
    if scelto == "osteria":
        return _osteria(dati)
    if scelto == "rivista":
        return _rivista(dati)
    if scelto == "griglia":
        return _griglia(dati)
    if scelto == "scena":
        return _scena(dati)
    return _essenziale(dati)
