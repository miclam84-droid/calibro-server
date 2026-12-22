"""Controlli senza browser per Analizza e Componi (girano anche in CI, dove Playwright non c'è).
Le prove complete nel browser sono in test_analizza_componi_playwright.py."""
import re

from js_funzioni import leggi


def _token(css, blocco, nome):
    """Valore esadecimale del token `nome` nel blocco CSS che comincia con `blocco`."""
    i = css.index(blocco)
    j = css.index("}", i)
    m = re.search(r"--%s:\s*(#[0-9A-Fa-f]{6})" % re.escape(nome), css[i:j])
    assert m, "token --%s non trovato in %s" % (nome, blocco)
    return m.group(1)


def _lum(hx):
    def c(v):
        v = v / 255.0
        return v / 12.92 if v <= 0.03928 else ((v + 0.055) / 1.055) ** 2.4
    r, g, b = (int(hx[k:k + 2], 16) for k in (1, 3, 5))
    return 0.2126 * c(r) + 0.7152 * c(g) + 0.0722 * c(b)


def _contrasto(a, b):
    la, lb = sorted((_lum(a), _lum(b)), reverse=True)
    return (la + 0.05) / (lb + 0.05)


def test_analizza_pulsanti_contrasto_nei_due_temi():
    pagina = leggi("templates/analizza.html")
    regola = re.search(r"\.an-go\{[^}]*\}", pagina).group(0)
    assert "color:#fff" in regola
    m = re.search(r"background:var\(--([a-z-]+)\)", regola)
    assert m, regola
    tok = m.group(1)
    css = leggi("static/matter-v5.css")
    giorno = _token(css, ":root{", tok)
    sera = _token(css, ':root[data-theme="dark"]{', tok)
    assert _contrasto("#ffffff", giorno) >= 4.5, (tok, giorno)
    assert _contrasto("#ffffff", sera) >= 4.5, (tok, sera)
    assert 'id="an-salva"' in pagina and 'class="an-go" id="an-salva"' in pagina   # «Salva» usa la stessa regola


def test_analizza_429_ha_il_suo_messaggio():
    pagina = leggi("templates/analizza.html")
    i = pagina.index("res.status===429")
    assert "Troppe richieste in poco tempo. Aspetta un minuto e riprova." in pagina[i:i + 400]


def test_analizza_si_riapre_dal_quaderno():
    assert 'get("ric")' in leggi("templates/analizza.html")
    q = leggi("templates/quaderno-nuovo.html")
    assert "analisi_preparazione" in q and "/analizza?ric=" in q


def test_componi_niente_invio_automatico_e_niente_codice():
    c = leggi("templates/componi-nuovo.html")
    assert '"/chiedi-nuovo?q=" +' not in c                  # mai la domanda nell'indirizzo
    assert "/static/chiedi-ponte.js" in c and "MatterPonte.vai(domanda, false)" in c
    assert 'class="esito-id"' not in c                      # il codice qr-… non si mostra
    assert "/menu-nuovo' + (id ? '?ric=' + encodeURIComponent(id)" in c
    assert "portaDaComponi" in leggi("static/menu-nuovo.js")
