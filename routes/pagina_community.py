# ============================================================
# routes/pagina_community.py — pagina «Vetrina del Banco»: RIMOSSA (decisione di
# Michele, 22/12). L'indirizzo /vetrina resta solo per non lasciare link rotti:
# rimanda (302) alla home /nuovo. Il template community-nuova.html è stato tolto.
# Le API della Vetrina rispondono 410 (routes/community.py). Nessun accesso al DB.
# ============================================================
from flask import Blueprint, redirect

bp_pag_community = Blueprint("pagina_community", __name__)


@bp_pag_community.route("/vetrina")
@bp_pag_community.route("/vetrina/")
@bp_pag_community.route("/vetrina/<path:resto>")
def vetrina(resto=None):
    """La Vetrina non esiste più: chi arriva da un vecchio link va alla home."""
    return redirect("/nuovo", code=302)
