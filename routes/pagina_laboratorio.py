# -*- coding: utf-8 -*-
# VECCHIO LABORATORIO SENSORIALE -> UN SOLO LABORATORIO (decisione di Michele, 22/12).
#
# Prima /laboratorio era una pagina a parte (doppione della scheda ingrediente) con tre
# strumenti: «Perché funziona», «Sostituisci», «Confronta». Ora c'è una pagina sola,
# /lab/<ingrediente> (la porta «Ingrediente» della home), che contiene il confronto.
# «Sostituisci» non c'è più: proponeva sostituti assurdi (uovo -> vongola, manzo).
#
# Qui restano solo i reindirizzamenti, così link vecchi e segnalibri non finiscono nel vuoto:
#   /laboratorio                     -> /nuovo#p-ingr-h (la ricerca ingrediente della home)
#   /laboratorio?ingrediente=x       -> /lab/x            (anche ?ing= ?a= ?q=)
#   /laboratorio?a=x&b=y             -> /lab/x?con=y      (apre il confronto già fatto)
#   /laboratorio/x                   -> /lab/x
#   /laboratorio/x/y                 -> /lab/x?con=y
# Gli endpoint dati /v1/laboratorio/* restano in routes/laboratorio_sensoriale.py.
from urllib.parse import quote

from flask import Blueprint, redirect, request

bp_pag_lab = Blueprint("pagina_laboratorio", __name__)

_CHIAVI_ING = ("ingrediente", "ing", "a", "q")
_CHIAVI_CON = ("con", "b")


def _pulito(v):
    v = (v or "").strip()
    return v[:120] if v else ""


def _url_lab(ing, con=""):
    """Indirizzo della pagina unica. Solo percorso relativo: niente redirect verso altri siti."""
    ing, con = _pulito(ing), _pulito(con)
    if not ing:
        return "/nuovo#p-ingr-h"
    url = "/lab/" + quote(ing, safe="")
    if con and con.lower() != ing.lower():
        url += "?con=" + quote(con, safe="")
    return url


def _primo(chiavi):
    for k in chiavi:
        v = _pulito(request.args.get(k))
        if v:
            return v
    return ""


def _no_cache(resp):
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    return resp


@bp_pag_lab.route("/laboratorio", methods=["GET"])
def pagina_laboratorio():
    """302 alla pagina unica del Laboratorio (con l'ingrediente, se c'è)."""
    return _no_cache(redirect(_url_lab(_primo(_CHIAVI_ING), _primo(_CHIAVI_CON)), code=302))


@bp_pag_lab.route("/laboratorio/<path:resto>", methods=["GET"])
def pagina_laboratorio_ingrediente(resto):
    """/laboratorio/x -> /lab/x ; /laboratorio/x/y -> /lab/x?con=y."""
    parti = [p for p in (resto or "").split("/") if p.strip()]
    ing = parti[0] if parti else ""
    con = parti[1] if len(parti) > 1 else _primo(_CHIAVI_CON)
    return _no_cache(redirect(_url_lab(ing, con), code=302))
