# ============================================================
# routes/admin_panel.py — endpoint per il Galileo Control Panel.
# /admin/context  -> metriche aggregate (auth PANEL_SECRET, contratto con Cifra)
# /admin/logs     -> consultazione log (auth ADMIN_SECRET)
# /admin/logs/summary -> errori per endpoint (auth ADMIN_SECRET)
# ============================================================
import os
import hmac

from flask import Blueprint, request, jsonify

import oss

bp = Blueprint("admin_panel", __name__)


def _admin_ok(req):
    """Auth admin: delega al controllo centrale admin_auth.admin_ok (header X-Admin-Secret o
    sessione admin; mai ?s=). Fail-closed se ADMIN_SECRET è assente."""
    import admin_auth
    return admin_auth.admin_ok(req)


@bp.route("/admin/context")
def admin_context():
    """Metriche aggregate lette dal Galileo Control Panel.
    Autenticato con PANEL_SECRET (segreto condiviso col pannello e con Cifra).
    ECCEZIONE C7, debito aperto: è l'unica rotta che accetta ancora un segreto in ?s= (PANEL_SECRET,
    non la chiave admin), perché Cifra e il pannello Galileo la chiamano da fuori così. Migrazione
    futura coordinata con loro: (1) accettare anche l'header X-Panel-Secret, (2) aggiornare i due
    client, (3) togliere ?s= e l'esenzione in admin_auth.ESENTI_SEGRETO_URL."""
    atteso = os.environ.get("PANEL_SECRET") or ""
    if not atteso or not hmac.compare_digest(str(request.args.get("s", "")), str(atteso)):
        return "Forbidden", 403
    return jsonify(oss.metriche())


@bp.route("/admin/logs", methods=["GET", "POST"])
def admin_logs():
    """Log recenti. ?level=ERROR|WARN|INFO  ?hours=24  ?limit=100"""
    if not _admin_ok(request):
        return "Forbidden", 403
    level = request.args.get("level")
    ore = request.args.get("hours", 24)
    limite = request.args.get("limit", 100)
    return jsonify(oss.logs_recenti(level=level, ore=ore, limite=limite))


@bp.route("/admin/logs/summary", methods=["GET", "POST"])
def admin_logs_summary():
    """Conteggio log per endpoint negli ultimi N giorni. ?days=7"""
    if not _admin_ok(request):
        return "Forbidden", 403
    giorni = request.args.get("days", 7)
    return jsonify(oss.logs_summary(giorni=giorni))
