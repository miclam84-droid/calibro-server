# -*- coding: utf-8 -*-
"""GET /img/c/<sha256>.jpg — foto dal NOSTRO disco (PR-I1, criterio C6).

Questa rotta LEGGE SOLO DAL DISCO. Non scarica mai niente e non accetta URL:
il nome deve essere esattamente 64 caratteri esadecimali minuscoli + ".jpg".
Qualsiasi altra cosa (../, maiuscole, altre estensioni, percorsi) -> 404.
I file li scrive solo immagini_locali.localizza / salva_bytes, lato server.

Cache del browser: un anno, immutable. E' onesto perche' il nome e' l'impronta
dei byte: sotto lo stesso nome il file non cambia mai.
"""
import os

from flask import Blueprint, abort, send_file

import immagini_locali

bp_img_locali = Blueprint("img_locali", __name__)

CACHE_IMMUTABILE = "public, max-age=31536000, immutable"


@bp_img_locali.route("/img/c/<string:nome>", methods=["GET"])
def img_locale(nome):
    percorso = immagini_locali.percorso_file(nome)
    if not percorso or not os.path.isfile(percorso):
        abort(404)
    resp = send_file(percorso, mimetype="image/jpeg", conditional=True, max_age=31536000)
    resp.headers["Cache-Control"] = CACHE_IMMUTABILE
    resp.headers["X-Content-Type-Options"] = "nosniff"
    return resp
