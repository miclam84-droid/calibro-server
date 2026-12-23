# -*- coding: utf-8 -*-
# FRONTEND R5 — ENDPOINT FOTO per il frontend ricomposto (matter3).
#
# GET /v1/foto-ingrediente-nuovo/<nome>: una foto EDITORIALE per un ingrediente,
# recuperata col sistema esistente (immagini.cerca_immagine), MAI reinventato.
#
# NOTA (strangler-fig): l'endpoint del vecchio FE sta in routes/pwa.py a
# /v1/foto-ingrediente/<nome> e torna un contratto diverso (autore/fonte_nome,
# niente campo `credito`). Non si tocca pwa.py. Il FE ricomposto ha il suo
# endpoint isolato (come /nuovo, /scopri-nuovo, /causa-nuovo), qui a
# /v1/foto-ingrediente-nuovo, che torna il contratto {url, credito, fonte}
# che le viste nuove consumano, col credito gia' composto da credito_immagine.
#
# ONESTA':
#  - la foto esce SOLO se trovata davvero. Niente placeholder, niente foto finta.
#  - quando c'e' una foto, il credito/attribuzione viaggia SEMPRE con l'URL.
#  - senza chiavi API (o se cerca_immagine solleva/non trova) -> {"url": null},
#    lo diciamo onestamente e il FE non mostra nessun box foto.
#
# CACHE in-memory per nome (TTL ~1h): non martellare le API stock a ogni vista.
# Isolato: non tocca nessuna pagina/endpoint esistente, registrato con una riga sola.
#
# PR-I2 (C6, 22/12): l'URL restituito NON e' piu' quello di Pexels/Pixabay. Il server
# scarica la foto UNA volta (immagini_locali.localizza: elenco chiuso di host, tetto di
# dimensione, riduzione a 640 px) e restituisce "/img/c/<sha256>.jpg" sul nostro dominio.
# Se la copia locale non riesce -> {"url": null} (nessuna foto, come gia' oggi quando manca).
# Crediti come chiedono Pexels e Pixabay: nome del fotografo + link alla pagina della foto
# + link alla fonte. I link sono solo <a>: il browser non chiede niente finche' non si clicca.
import time
import urllib.parse

from flask import Blueprint, jsonify, render_template, make_response

bp_foto_nuovo = Blueprint("foto_nuovo", __name__)


@bp_foto_nuovo.route("/foto-nuovo", methods=["GET"])
def foto_nuovo_pagina():
    """ENTRATA FOTO — "Fotografa cosa hai sul banco" (strangler-fig, isolata).

    Pagina nuova nel sistema di design congelato (matter3.css). Fa fetch
    client-side di POST /v1/menu/riconosci-ingredienti (routes/api.py): carichi
    fino a 6 foto, il riconoscimento è gratuito, gli ingredienti riconosciuti
    diventano link a /lab/<ingrediente>. Nessuna logica dati qui.
    NON tocca nessuna pagina/endpoint del FE esistente. Stesso pattern delle
    altre viste *-nuovo: render_template + header anti-cache."""
    resp = make_response(render_template("foto-nuovo.html"))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp

# cache a livello di modulo: nome(lower) -> {"ts": epoch, "payload": {...}}
_CACHE = {}
_TTL = 3600  # ~1 ora


def _da_cache(chiave):
    voce = _CACHE.get(chiave)
    if not voce:
        return None
    if (time.time() - voce["ts"]) > _TTL:
        # scaduta: la togliamo e rifacciamo la ricerca
        _CACHE.pop(chiave, None)
        return None
    return voce["payload"]


def _in_cache(chiave, payload):
    _CACHE[chiave] = {"ts": time.time(), "payload": payload}
    return payload


# Fonti ammesse per le foto degli ingredienti e loro home (link "visibile" richiesto).
FONTI = {
    "Pexels": {"home": "https://www.pexels.com", "host": {"www.pexels.com", "pexels.com"}},
    "Pixabay": {"home": "https://pixabay.com", "host": {"pixabay.com"}},
}


def _link_pagina(url, fonte_nome):
    """Link alla pagina della foto sul sito della fonte, solo se https e dell'host giusto."""
    info = FONTI.get(fonte_nome)
    if not info or not isinstance(url, str):
        return ""
    try:
        p = urllib.parse.urlsplit(url.strip())
    except ValueError:
        return ""
    if p.scheme != "https" or (p.hostname or "").lower() not in info["host"] or p.username:
        return ""
    return url.strip()


def payload_foto(img):
    """Dalla foto trovata da immagini.py al contratto per le pagine, con la copia locale.
    None se la fonte non e' ammessa o la copia locale non riesce."""
    if not img or not img.get("url"):
        return None
    fonte_nome = img.get("fonte_nome", "") or ""
    if fonte_nome not in FONTI:
        return None  # es. Unsplash: non copiabile per regola, quindi non la mostriamo
    import immagini_locali
    pagina = _link_pagina(img.get("fonte", ""), fonte_nome)
    # chiave d'indice = pagina della foto (stabile); gli URL pixabay.com/get cambiano ogni 24 ore
    locale = immagini_locali.localizza(img["url"], chiave=pagina or None)
    if not locale:
        return None
    import immagini
    return {
        "url": locale,
        "credito": immagini.credito_immagine(img.get("autore", ""), fonte_nome),
        "fonte": fonte_nome,
        "autore": img.get("autore", "") or "",
        "fonte_url": pagina,
        "fonte_home": FONTI[fonte_nome]["home"],
    }


@bp_foto_nuovo.route("/v1/foto-ingrediente-nuovo/<path:nome>", methods=["GET"])
def foto_ingrediente(nome):
    """Una foto editoriale per <nome>, via immagini.cerca_immagine_ingrediente (sistema esistente).
    Trovata e copiata sul nostro disco -> {url:"/img/c/...", credito, fonte, autore, fonte_url,
    fonte_home}. Non trovata / nessuna chiave / copia non riuscita / errore -> {url: null}."""
    chiave = (nome or "").strip().lower()
    if not chiave:
        return jsonify({"url": None})

    cached = _da_cache(chiave)
    if cached is not None:
        return jsonify(cached)

    # default onesto: nessuna foto
    payload = {"url": None}
    try:
        import immagini
        # FOTO DI INGREDIENTE -> ricerca SEVERA (cerca_immagine_ingrediente), la STESSA
        # dei nodi del grafo: solo stock pertinente, niente Wikimedia, niente piatti.
        # Prima l'hero usava cerca_immagine (editoriale, lasca) e pescava i piatti
        # (es. 'pomodoro' -> pasta al pomodoro). Ora hero e nodi sono coerenti.
        img = immagini.cerca_immagine_ingrediente(nome)
        payload = payload_foto(img) or {"url": None}
    except Exception:
        # qualunque eccezione da immagini.py -> restiamo sul default onesto {url: null},
        # senza rompere la vista.
        payload = {"url": None}

    return jsonify(_in_cache(chiave, payload))
