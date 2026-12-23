# affiliati.py - UNICO punto che costruisce i link affiliati (Amazon e negozi esterni).
#
# Regole (docs/sprint6/AFFILIATI-STATO-E-PIANO-22-12.md, §2.1 e §4.2):
# - Il tag Amazon si legge SOLO dalla variabile d'ambiente AMAZON_TAG (su Railway).
#   Nessun tag scritto nel codice, nessun tag di ripiego: il repository e' pubblico.
# - Tag vuoto o assente = NESSUN link Amazon (le funzioni ritornano None).
# - Link a una pagina prodotto (amazon.it/dp/<ASIN>) SOLO per ASIN segnati
#   "verificato": True nei dati dei libri (oggi nessuno lo e'). Un ASIN sbagliato porta
#   al prodotto sbagliato: meglio nessun link.
# - Link di ricerca Amazon (amazon.it/s?k=...): servono il tag E la bandiera
#   AMAZON_LINK_RICERCA_ATTIVI=1 (spenta per default).
# - Negozi esterni (Tannico, Vivino, Callmewine, Special Ingredients): tutti spenti
#   con l'unica bandiera LINK_NEGOZI_ATTIVI=1 (spenta per default).
# - Quando un link Amazon viene restituito, la risposta porta anche il testo di
#   trasparenza (Accordo Operativo Amazon.it, art. 5) e l'attributo rel da usare.
# - Solo link di testo: niente immagini, script o widget Amazon. Niente prezzi
#   (vietati senza le API di Amazon).

import os
import re
from urllib.parse import urlsplit, urlunsplit, parse_qsl, urlencode

# Testo di trasparenza. Il testo UFFICIALE per Amazon.it e' quello italiano (Accordo
# Operativo, art. 5), da riportare identico. EN ed ES sono traduzioni fedeli, da usare
# solo nelle pagine in quelle lingue; in caso di dubbio vale l'italiano.
TRASPARENZA_AMAZON = {
    "it": "In qualità di Affiliato Amazon io ricevo un guadagno dagli acquisti idonei",
    "en": "As an Amazon Associate I earn from qualifying purchases",
    "es": "Como Afiliado de Amazon, obtengo ingresos por las compras que cumplen los requisitos",
}
TRASPARENZA_UFFICIALE_LINGUA = "it"

# Attributo rel per i frontend che mostrano questi link. NIENTE "noreferrer":
# Amazon vieta di nascondere il sito di origine (Accordo Operativo, art. 6).
REL_LINK_AFFILIATI = "sponsored nofollow noopener"

_ASIN_RE = re.compile(r"^[A-Z0-9]{10}$")
_ISBN10_RE = re.compile(r"^[0-9]{9}[0-9X]$")


def _bandiera(nome):
    return (os.environ.get(nome, "") or "").strip().lower() in ("1", "true", "yes", "si", "sì")


def amazon_tag():
    """Il tag Amazon, letto SOLO da AMAZON_TAG. Stringa vuota se assente."""
    return (os.environ.get("AMAZON_TAG", "") or "").strip()


def link_ricerca_attivi():
    """Bandiera unica per i link di ricerca Amazon (spenta per default)."""
    return _bandiera("AMAZON_LINK_RICERCA_ATTIVI")


def negozi_attivi():
    """Bandiera unica per i negozi esterni: vino, birra, ingredienti (spenta per default)."""
    return _bandiera("LINK_NEGOZI_ATTIVI")


def isbn10_valido(codice):
    """Controlla la cifra di controllo di un ISBN-10 (somma pesata 10..1 divisibile per 11)."""
    c = (codice or "").strip().upper()
    if not _ISBN10_RE.match(c):
        return False
    tot = 0
    for i, ch in enumerate(c):
        v = 10 if ch == "X" else int(ch)
        tot += (10 - i) * v
    return tot % 11 == 0


def asin_formato_valido(asin):
    """10 caratteri maiuscoli/cifre; se ha la forma di un ISBN-10 deve averne la cifra di controllo."""
    a = (asin or "").strip().upper()
    if not _ASIN_RE.match(a):
        return False
    if _ISBN10_RE.match(a):
        return isbn10_valido(a)
    return True


def amazon_dp_url(asin, verificato):
    """Link a una pagina prodotto Amazon.it. None se: tag assente, ASIN non verificato
    (verificato deve essere esattamente True) o ASIN con formato errato."""
    tag = amazon_tag()
    if not tag or verificato is not True or not asin_formato_valido(asin):
        return None
    return "https://www.amazon.it/dp/" + asin.strip().upper() + "?" + urlencode({"tag": tag})


def amazon_ricerca_url(testo):
    """Link di ricerca Amazon.it. None se tag assente o bandiera di ricerca spenta."""
    tag = amazon_tag()
    testo = (testo or "").strip()
    if not tag or not link_ricerca_attivi() or not testo:
        return None
    return "https://www.amazon.it/s?" + urlencode({"k": testo, "tag": tag})


def campi_trasparenza(lang="it"):
    """Campi da aggiungere a una risposta che contiene almeno un link Amazon."""
    lang = (lang or "it").strip().lower()
    if lang not in TRASPARENZA_AMAZON:
        lang = "it"
    return {
        "trasparenza": TRASPARENZA_AMAZON[lang],
        "trasparenza_it": TRASPARENZA_AMAZON["it"],   # testo ufficiale Amazon.it
        "rel": REL_LINK_AFFILIATI,
    }


def aggiungi_parametri(url, extra):
    """Aggiunge parametri a un URL che ne ha gia' (niente piu' '?q=...?ref=')."""
    parti = urlsplit(url)
    q = parse_qsl(parti.query, keep_blank_values=True)
    q.extend(extra)
    return urlunsplit((parti.scheme, parti.netloc, parti.path, urlencode(q), parti.fragment))


def parametri_tag_negozio(valore):
    """Il tag di un negozio da variabile d'ambiente: 'ref=abc', '?ref=abc' o solo 'abc'
    (diventa ref=abc). Ritorna una lista di coppie (nome, valore)."""
    v = (valore or "").strip().lstrip("?&")
    if not v:
        return []
    if "=" in v:
        return [(k, val) for k, val in parse_qsl(v, keep_blank_values=False) if k]
    return [("ref", v)]


def url_negozio(base, parametri, tag_env=""):
    """URL di ricerca di un negozio esterno, ben formato. None se i negozi sono spenti."""
    if not negozi_attivi():
        return None
    url = aggiungi_parametri(base, list(parametri))
    tag = parametri_tag_negozio(os.environ.get(tag_env, "")) if tag_env else []
    if tag:
        url = aggiungi_parametri(url, tag)
    return url
