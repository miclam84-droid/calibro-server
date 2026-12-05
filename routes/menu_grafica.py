# -*- coding: utf-8 -*-
# Grafiche deterministiche della carta — layout disegnati a mano, applicati dal codice.
# L'AI mette solo il CONTENUTO; il design è fisso e di qualità garantita.
# Due template veri: "essenziale" (grotesk moderno) e "osteria" (serif caldo).
# render_carta(template, dati) -> HTML completo (web/QR; lo stesso HTML può andare a un PDF-service).
#
# dati = {
#   "titolo": str, "locale": str, "note": str, "logo": url|"", "footer": str|"",
#   "accent": "#rrggbb"|"",                      # override opzionale del ristoratore
#   "sezioni": [ (nome_sezione, [voce, ...]), ... ],
#   "legenda": [ (id_allergene, nome), ... ],    # già filtrata sugli allergeni usati
# }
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


# ============================================================
# ESSENZIALE — grotesk moderno, struttura a due colonne, aria
# ============================================================
def _essenziale(d):
    acc = _valid_hex(d.get("accent")) or "#9E4D1C"
    sez_html = ""
    for nome_sez, voci in d.get("sezioni", []):
        righe = ""
        for v in voci:
            diet = _diet_txt(v.get("dieta"))
            pz = _esc(v.get("prezzo", ""))
            righe += f'''
            <div class="v">
              <div class="v-top">
                <span class="v-nome">{_esc(v.get("nome",""))}{_allnum(v.get("allergeni"))}</span>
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
    leg = " · ".join(f'<b>{i}</b> {_esc(t)}' for i, t in d.get("legenda", []))
    legenda_html = ""
    if leg:
        legenda_html = (f'<div class="foot"><span class="foot-lab">Allergeni</span>{leg}'
                        f'<div class="foot-note">I numeri accanto a ogni piatto indicano gli allergeni '
                        f'(Reg. UE 1169/2011).</div></div>')
    logo_html = f'<img class="logo" src="{_esc(d.get("logo"))}" alt="">' if d.get("logo") else ""
    note_html = f'<div class="note">{_esc(d.get("note"))}</div>' if d.get("note") else ""
    foot_txt = _esc(d.get("footer")) if d.get("footer") else "Creato con Matter"
    return f'''<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{_esc(d.get("titolo","Menu"))}</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Space+Grotesk:wght@400;500;600;700&family=Inter:wght@400;500&display=swap" rel="stylesheet">
<style>
  @page {{ size:A4; margin:16mm; }}
  :root{{ --bg:#FBFAF7; --ink:#15110D; --mut:#6B655C; --acc:{acc}; --line:#E7E2D8; }}
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:var(--bg);color:var(--ink);font-family:'Inter',system-ui,sans-serif;
        -webkit-font-smoothing:antialiased;padding:56px 48px 40px}}
  .wrap{{max-width:680px;margin:0 auto}}
  .masthead{{margin-bottom:48px}}
  .logo{{max-height:72px;max-width:200px;object-fit:contain;display:block;margin-bottom:18px}}
  .mast-kick{{font-family:'Space Grotesk';font-size:12px;letter-spacing:.32em;text-transform:uppercase;color:var(--acc);font-weight:600}}
  .mast-tit{{font-family:'Space Grotesk';font-weight:700;font-size:48px;line-height:1.0;letter-spacing:-.02em;margin-top:12px}}
  .sez{{display:grid;grid-template-columns:140px 1fr;gap:26px;padding:28px 0;border-top:1px solid var(--line)}}
  .sez:first-of-type{{border-top:2px solid var(--ink)}}
  .sez-lab{{font-family:'Space Grotesk';font-weight:600;font-size:13px;letter-spacing:.14em;text-transform:uppercase;color:var(--acc);padding-top:4px}}
  .v{{margin-bottom:20px}} .v:last-child{{margin-bottom:0}}
  .v-top{{display:flex;justify-content:space-between;align-items:baseline;gap:16px}}
  .v-nome{{font-family:'Space Grotesk';font-weight:600;font-size:17px;letter-spacing:-.01em}}
  .v-prezzo{{font-family:'Space Grotesk';font-weight:600;font-size:17px;color:var(--acc);white-space:nowrap}}
  .v-desc{{font-size:13.5px;line-height:1.5;color:var(--mut);margin-top:5px;max-width:46ch}}
  .v-diet{{font-size:10.5px;letter-spacing:.08em;text-transform:uppercase;color:var(--mut);opacity:.75;margin-top:6px}}
  sup.al{{font-size:9px;color:var(--mut);font-weight:500;margin-left:2px;top:-.6em}}
  .note{{margin-top:30px;font-size:12.5px;line-height:1.5;color:var(--mut)}}
  .foot{{margin-top:36px;padding-top:16px;border-top:1px solid var(--line);font-size:11px;line-height:1.6;color:var(--mut)}}
  .foot b{{color:var(--ink)}}
  .foot-lab{{font-family:'Space Grotesk';font-weight:600;letter-spacing:.14em;text-transform:uppercase;font-size:10px;color:var(--acc);display:block;margin-bottom:5px}}
  .foot-note{{margin-top:6px;opacity:.75}}
  .credit{{margin-top:22px;font-size:10.5px;letter-spacing:.1em;text-transform:uppercase;color:var(--mut);opacity:.5}}
  @media print{{ body{{padding:0}} }}
</style></head><body><div class="wrap">
  <div class="masthead">{logo_html}
    {f'<div class="mast-kick">{_esc(d.get("locale"))}</div>' if d.get("locale") else ''}
    <h1 class="mast-tit">{_esc(d.get("titolo","Menu"))}</h1>
  </div>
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
    sez_html = ""
    for nome_sez, voci in d.get("sezioni", []):
        righe = ""
        for v in voci:
            diet = _diet_txt(v.get("dieta"))
            pz = _esc(v.get("prezzo", ""))
            righe += f'''
            <div class="v">
              <div class="v-top">
                <span class="v-nome">{_esc(v.get("nome",""))}{_allnum(v.get("allergeni"))}</span>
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
    leg = " · ".join(f'<b>{i}</b> {_esc(t)}' for i, t in d.get("legenda", []))
    legenda_html = ""
    if leg:
        legenda_html = (f'<div class="foot"><span class="foot-lab">Allergeni</span>{leg}'
                        f'<div class="foot-note">I numeri accanto a ogni piatto indicano gli allergeni '
                        f'(Reg. UE 1169/2011).</div></div>')
    logo_html = f'<img class="logo" src="{_esc(d.get("logo"))}" alt="">' if d.get("logo") else ""
    note_html = f'<div class="note">{_esc(d.get("note"))}</div>' if d.get("note") else ""
    foot_txt = _esc(d.get("footer")) if d.get("footer") else "Creato con Matter"
    return f'''<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{_esc(d.get("titolo","Menu"))}</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Fraunces:opsz,wght@9..144,400;9..144,500;9..144,600&family=Fraunces:ital,opsz,wght@1,9..144,400&display=swap" rel="stylesheet">
<style>
  @page {{ size:A4; margin:16mm; }}
  :root{{ --bg:#F6F1E7; --ink:#241C14; --mut:#73685A; --acc:{acc}; --line:#D9CDB8; }}
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:var(--bg);color:var(--ink);font-family:'Fraunces',Georgia,serif;
        -webkit-font-smoothing:antialiased;padding:52px 48px 40px}}
  .wrap{{max-width:660px;margin:0 auto}}
  .masthead{{text-align:center;margin-bottom:44px}}
  .logo{{max-height:76px;max-width:200px;object-fit:contain;margin:0 auto 16px;display:block}}
  .mast-tit{{font-weight:600;font-size:44px;line-height:1.05;letter-spacing:-.01em}}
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
  {sez_html}
  {note_html}
  {legenda_html}
  <div class="credit">{foot_txt}</div>
</div></body></html>'''


# ============================================================
# NOTTURNO — elegante da bar/sera: display serif, cornice, fregio, leader puntinati.
# Variante CHIARA di default (print-safe per autostampa A4); SCURA su richiesta (schermo/QR).
# ============================================================
def _notturno(d):
    scuro = (d.get("variante") or "").strip().lower() == "scuro"
    acc = _valid_hex(d.get("accent")) or ("#C8962F" if scuro else "#9E4D1C")
    if scuro:
        bg, body_bg, ink, mut, line, acc2 = "#16120D", "#0d0a07", "#ECE2D2", "#a99a84", "#352c21", acc
        frame1, frame2 = "#352c21", "rgba(200,150,47,.18)"
    else:
        bg, body_bg, ink, mut, line, acc2 = "#F7F3EA", "#EDE7DA", "#201A12", "#6B5F4C", "#E0D7C4", acc
        frame1, frame2 = "#E0D7C4", "rgba(158,77,28,.22)"
    sez_html = ""
    for nome_sez, voci in d.get("sezioni", []):
        righe = ""
        for v in voci:
            diet = _diet_txt(v.get("dieta"))
            pz = _esc(v.get("prezzo", ""))
            righe += f'''
            <div class="v">
              <div class="v-top">
                <span class="v-nome">{_esc(v.get("nome",""))}{_allnum(v.get("allergeni"))}</span>
                <span class="v-dot"></span>
                {f'<span class="v-prezzo">{pz}</span>' if pz else ''}
              </div>
              {f'<div class="v-desc">{_esc(v.get("descrizione",""))}</div>' if v.get("descrizione") else ''}
              {f'<div class="v-diet">{_esc(diet)}</div>' if diet else ''}
            </div>'''
        lab = _esc(nome_sez) if (nome_sez or "").strip() else ""
        sez_html += f'''
        <section class="sez">
          {f'<div class="sez-lab"><span class="t">{lab}</span><span class="l"></span></div>' if lab else ''}
          {righe}
        </section>'''
    leg = " · ".join(f'<b>{i}</b> {_esc(t)}' for i, t in d.get("legenda", []))
    legenda_html = ""
    if leg:
        legenda_html = (f'<div class="foot"><span class="foot-lab">Allergeni</span>{leg}'
                        f'<div class="foot-note">I numeri accanto a ogni piatto indicano gli allergeni '
                        f'(Reg. UE 1169/2011).</div></div>')
    logo_html = f'<img class="logo" src="{_esc(d.get("logo"))}" alt="">' if d.get("logo") else ""
    note_html = f'<div class="note">{_esc(d.get("note"))}</div>' if d.get("note") else ""
    foot_txt = _esc(d.get("footer")) if d.get("footer") else "Creato con Matter"
    return f'''<!doctype html><html lang="it"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><title>{_esc(d.get("titolo","Menu"))}</title>
<link rel="preconnect" href="https://fonts.googleapis.com"><link rel="preconnect" href="https://fonts.gstatic.com" crossorigin>
<link href="https://fonts.googleapis.com/css2?family=Playfair+Display:ital,wght@0,500;0,600;0,700;1,500&family=Archivo:wght@400;500;600&display=swap" rel="stylesheet">
<style>
  @page {{ size:A4; margin:14mm; }}
  :root{{ --bg:{bg}; --ink:{ink}; --mut:{mut}; --acc:{acc}; --acc2:{acc2}; --line:{line}; }}
  *{{box-sizing:border-box;margin:0;padding:0}}
  body{{background:{body_bg};color:var(--ink);font-family:'Archivo',system-ui,sans-serif;-webkit-font-smoothing:antialiased}}
  .wrap{{max-width:700px;margin:0 auto;background:var(--bg);padding:54px 56px 44px;position:relative}}
  .wrap:before{{content:"";position:absolute;inset:18px;border:1px solid {frame1};pointer-events:none}}
  .wrap:after{{content:"";position:absolute;inset:23px;border:1px solid {frame2};pointer-events:none}}
  .masthead{{text-align:center;position:relative;margin-bottom:30px}}
  .logo{{max-height:70px;max-width:190px;object-fit:contain;margin:0 auto 14px;display:block}}
  .mast-kick{{font-weight:600;font-size:11px;letter-spacing:.4em;text-transform:uppercase;color:var(--acc);margin-bottom:12px}}
  .mast-tit{{font-family:'Playfair Display',Georgia,serif;font-weight:700;font-size:46px;line-height:1.0;letter-spacing:.01em}}
  .orn{{display:flex;align-items:center;justify-content:center;gap:12px;margin-top:18px}}
  .orn .bar{{height:1px;width:80px;background:linear-gradient(90deg,transparent,var(--acc))}}
  .orn .bar.r{{background:linear-gradient(90deg,var(--acc),transparent)}}
  .orn .dia{{width:6px;height:6px;background:var(--acc);transform:rotate(45deg)}}
  .sez{{margin-top:28px}}
  .sez-lab{{display:flex;align-items:center;gap:12px;margin-bottom:14px}}
  .sez-lab .t{{font-weight:600;font-size:12px;letter-spacing:.3em;text-transform:uppercase;color:var(--acc2)}}
  .sez-lab .l{{flex:1;height:1px;background:var(--line)}}
  .v{{margin-bottom:16px}}
  .v-top{{display:flex;align-items:baseline}}
  .v-nome{{font-family:'Playfair Display',Georgia,serif;font-weight:500;font-size:19px}}
  .v-dot{{flex:1;border-bottom:1px dotted var(--line);margin:0 9px;transform:translateY(-4px)}}
  .v-prezzo{{font-family:'Playfair Display',Georgia,serif;font-size:19px;color:var(--acc2);white-space:nowrap}}
  .v-desc{{font-size:13px;line-height:1.5;color:var(--mut);margin-top:4px;max-width:52ch}}
  .v-diet{{font-size:10px;letter-spacing:.12em;text-transform:uppercase;color:var(--mut);opacity:.8;margin-top:5px}}
  sup.al{{font-size:9px;color:var(--acc);font-weight:600;margin-left:2px;top:-.7em}}
  .note{{margin-top:26px;font-size:12.5px;line-height:1.5;color:var(--mut);text-align:center;font-family:'Playfair Display',serif;font-style:italic}}
  .foot{{margin-top:32px;padding-top:15px;border-top:1px solid var(--line);font-size:11px;line-height:1.6;color:var(--mut);text-align:center}}
  .foot b{{color:var(--ink)}}
  .foot-lab{{font-weight:600;letter-spacing:.2em;text-transform:uppercase;font-size:10px;color:var(--acc);display:block;margin-bottom:5px}}
  .foot-note{{margin-top:6px;opacity:.8}}
  .credit{{margin-top:18px;font-size:10px;letter-spacing:.3em;text-transform:uppercase;color:var(--acc);opacity:.7;text-align:center}}
  @media print{{ body{{background:var(--bg)}} }}
</style></head><body><div class="wrap">
  <div class="masthead">{logo_html}
    {f'<div class="mast-kick">{_esc(d.get("locale"))}</div>' if d.get("locale") else ''}
    <h1 class="mast-tit">{_esc(d.get("titolo","Menu"))}</h1>
    <div class="orn"><span class="bar"></span><span class="dia"></span><span class="bar r"></span></div>
  </div>
  {sez_html}
  {note_html}
  {legenda_html}
  <div class="credit">{foot_txt}</div>
</div></body></html>'''


# alias dei vecchi temi -> nuovi design (ogni menu esistente prende la grafica nuova)
_ALIAS = {
    "essenziale": "essenziale", "minimal": "essenziale", "minimal-blueprint": "essenziale",
    "gastro-bistrot": "essenziale", "scuro": "essenziale", "matter-verde": "essenziale",
    "osteria": "osteria", "elegante": "osteria", "enoteca-classica": "osteria",
    "notturno": "notturno", "bar": "notturno", "notte": "notturno", "cocktail": "notturno",
}

TEMPLATES = [
    {"id": "essenziale", "nome": "Essenziale", "descrizione": "Grotesk moderno, struttura a due colonne, molta aria"},
    {"id": "osteria", "nome": "Osteria", "descrizione": "Serif caldo ad alto contrasto, masthead centrato, classico d'autore"},
    {"id": "notturno", "nome": "Notturno", "descrizione": "Elegante da bar/sera: display serif, cornice, leader puntinati. Chiaro (stampa) o scuro (schermo)."},
]


def render_carta(template, dati):
    """Dispatch deterministico: nome template (o alias) -> design. Fallback: essenziale."""
    scelto = _ALIAS.get((template or "").strip().lower(), "essenziale")
    if scelto == "osteria":
        return _osteria(dati)
    if scelto == "notturno":
        return _notturno(dati)
    return _essenziale(dati)
