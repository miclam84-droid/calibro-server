"""Community «Vetrina del Banco» — RIMOSSA (decisione di Michele, 22/12).

La Vetrina era il feed pubblico delle ricette pubblicate dagli utenti, con «Clona» e un
profilo pubblico con contatto esterno (telefono WhatsApp o handle Telegram/LinkedIn/Instagram).
Michele ha deciso di toglierla dall'app.

Cosa fa adesso questo file:
- ogni API della Vetrina risponde 410 («funzione rimossa») con un JSON chiaro;
- nessuna rotta legge o scrive il database: qui non si importa nemmeno db.py
  (prima ogni chiamata faceva anche CREATE TABLE IF NOT EXISTS: non più);
- anche /admin/popola-feed (serviva solo a riempire il feed della Vetrina) risponde 410.

I DATI NON SI CANCELLANO qui. Le righe già scritte restano nel database, nelle tabelle:
- ricette_pubbliche (id, device_id, autore_nome, autore_postazione, ricetta_id, nome,
  dati JSONB, lingua, dal_team, creato_il);
- profili (device_id, nome, postazione, contatto_tipo, contatto_valore, creato_il).
Se e quando cancellarle lo decidono Michele e il revisore, con un comando separato e un
dry-run. La cancellazione dell'account (cancellazione_account.py) continua a pulire
queste due tabelle per l'utente che si cancella.
"""
from flask import Blueprint, jsonify

bp_community = Blueprint("community", __name__)

MESSAGGIO_RIMOSSA = ("La Vetrina del Banco è stata rimossa da Matter. "
                     "I tuoi appunti restano nel Quaderno.")


def risposta_rimossa():
    """410 Gone, senza toccare il database."""
    return jsonify({"ok": False, "errore": "funzione rimossa", "funzione": "vetrina",
                    "messaggio": MESSAGGIO_RIMOSSA}), 410


@bp_community.route("/v1/community/pubblica", methods=["GET", "POST"])
def pubblica_ricetta():
    return risposta_rimossa()


@bp_community.route("/v1/community/feed", methods=["GET", "POST"])
def feed():
    return risposta_rimossa()


@bp_community.route("/v1/community/profilo", methods=["GET", "POST"])
def profilo():
    return risposta_rimossa()


@bp_community.route("/v1/community/clona", methods=["GET", "POST"])
def clona():
    return risposta_rimossa()


@bp_community.route("/admin/popola-feed", methods=["GET", "POST"])
def admin_popola_feed():
    """Serviva solo a riempire il feed della Vetrina con ricette «dal Team»: disattivata.
    Nessun controllo del segreto: la risposta è la stessa per tutti e non tocca nulla."""
    return risposta_rimossa()
