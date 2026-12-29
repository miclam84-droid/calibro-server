# ============================================================
# routes/misc.py — Stripe, feedback utente, supporto.
# Dipende da: db, auth, notifiche.
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
from flask import Blueprint, request, jsonify
from db import _get_conn, _release_conn
from auth import _utente_da_token, _admin_autenticato
from utils import entro_limite_ai_pubblico
from notifiche import _invia_email_resend
from config import DATABASE_URL
from ai import _haiku_raw
import os, json, traceback
import html as _html
import re as _re_var
import oss
import collegamento as _coll  # D0 M3: decoratore unico sulle rotte del perimetro Cifra
bp = Blueprint("misc", __name__)

# una VARIETA vera e' un cultivar dell'ingrediente, NON: olio/estratto, preparazione/derivato, falso-match di
# prefisso (melaleuca/melanzane contengono "mela" ma non sono mele). Questo filtro pulisce il raggruppamento tipo_base.
_PAROLE_NON_VARIETA = ["olio","estratto","essenza","aroma","succo","amido","malto","sciroppo","farina di",
    "fritt","cotto","cotta","cruda","crudo","sott'olio","sottolio","in salamoia","scorza","buccia","polpa di",
    "tagliat","essiccat","congelat","surgelat","in scatola","conserva","polvere","concentrato","passata",
    "pure","salsa","aceto ","secco","secca","affumicat","modificat","candit","sciroppat","sgocciolat"]
def _e_vera_varieta(nome_base, nome_cand, dv):
    if dv.get("e_preparazione"): return False
    nml = nome_cand.lower()
    if any(p in nml for p in _PAROLE_NON_VARIETA): return False
    nb = nome_base.lower().strip()
    # se il nome del candidato contiene il nome-base, dev'essere come PAROLA INTERA (mela si, melaleuca no)
    if nb in nml:
        if not _re_var.search(r'(^|[^a-zà-ÿ])' + _re_var.escape(nb) + r'([^a-zà-ÿ]|$)', nml):
            return False
    return True


@bp.route("/v1/stripe/checkout", methods=["POST"])
def stripe_checkout():
    """GT8 — Crea sessione Stripe Checkout per abbonamento Pro.
    Richiede STRIPE_SECRET_KEY nelle variabili Railway."""
    token = request.headers.get("Authorization","").replace("Bearer ","")
    user_id = _utente_da_token(token)
    if not user_id:
        return jsonify({"errore":"autenticazione richiesta"}), 401
    
    stripe_key = os.environ.get("STRIPE_SECRET_KEY")
    if not stripe_key:
        return jsonify({"errore":"pagamenti non configurati"}), 503
    
    try:
        import urllib.request, urllib.parse
        # crea sessione checkout Stripe
        body = urllib.parse.urlencode({
            "mode": "subscription",
            "payment_method_types[]": "card",
            "line_items[0][price]": os.environ.get("STRIPE_PRICE_PRO",""),
            "line_items[0][quantity]": "1",
            "success_url": f"{request.host_url}?piano=pro&success=1",
            "cancel_url": f"{request.host_url}?cancel=1",
            "metadata[user_id]": str(user_id)
        }).encode()
        req = urllib.request.Request(
            "https://api.stripe.com/v1/checkout/sessions",
            data=body,
            headers={"Authorization": f"Bearer {stripe_key}"},
            method="POST"
        )
        with urllib.request.urlopen(req, timeout=15) as r:
            data = json.loads(r.read())
        return jsonify({"url": data.get("url"), "checkout_url": data.get("url"), "session_id": data.get("id")})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500

@bp.route("/v1/stripe/webhook", methods=["POST"])
def stripe_webhook():
    """GT8 — Webhook Stripe: aggiorna piano utente a Pro dopo pagamento.
    Irrobustito: verifica firma (se configurata), idempotenza via stripe_events,
    e gestione errori corretta (500 se il DB fallisce → Stripe riprova).
    """
    stripe_key = os.environ.get("STRIPE_SECRET_KEY")
    if not stripe_key:
        # Stripe non configurato (pre-P.IVA): accetta senza agire.
        return jsonify({"ok": True})

    payload = request.get_data()

    # 1. Firma Stripe OBBLIGATORIA quando Stripe è attivo (STRIPE_SECRET_KEY presente).
    webhook_secret = os.environ.get("STRIPE_WEBHOOK_SECRET")
    if not webhook_secret:
        # Stripe configurato ma manca il secret del webhook: NON fidarsi di un payload
        # non firmato (prima: json.loads grezzo + UPDATE piano='pro' dal payload →
        # chiunque poteva attivarsi Pro gratis). Meglio rifiutare: Stripe riprova.
        return jsonify({"errore": "webhook non configurato (STRIPE_WEBHOOK_SECRET mancante)"}), 503
    try:
        import stripe as _stripe
        sig = request.headers.get("Stripe-Signature", "")
        event = _stripe.Webhook.construct_event(payload, sig, webhook_secret)
        data = event  # oggetto verificato
    except Exception:
        # firma non valida → rifiuta (non è Stripe o payload manomesso)
        return jsonify({"errore": "firma non valida"}), 400

    event_id = data.get("id", "")
    event_type = data.get("type", "")

    if event_type not in ("checkout.session.completed", "customer.subscription.created"):
        return jsonify({"ok": True, "ignorato": event_type})

    obj = data.get("data", {}).get("object", {})
    user_id = obj.get("metadata", {}).get("user_id")
    if not user_id or not DATABASE_URL:
        return jsonify({"ok": True, "nota": "nessun user_id o db"})
    # Account cancellati (revisore 19/12 notte, secondo giro): l'utente si riconosce SOLO
    # dall'id di una riga `utenti` che esiste ADESSO, mai dall'email, mai creandone una.
    # La cancellazione toglie la riga e gli id SERIAL non si riusano: un evento tardivo per
    # un account cancellato non trova nessuno. Un id non numerico conta come inesistente.
    try:
        uid = int(str(user_id).strip())
    except (TypeError, ValueError):
        uid = None

    # 2. Idempotenza + 3. gestione errori corretta.
    # Se il DB fallisce, restituiamo 500: Stripe riprova (non perdiamo il pagamento).
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        # tabella eventi processati (idempotenza) — creata al volo se non esiste
        cur.execute("""
            CREATE TABLE IF NOT EXISTS stripe_events (
                event_id TEXT PRIMARY KEY,
                event_type TEXT,
                user_id TEXT,
                ts TIMESTAMPTZ DEFAULT NOW()
            )
        """)
        # se l'evento è già stato processato, esci senza riscrivere
        if event_id:
            cur.execute("SELECT 1 FROM stripe_events WHERE event_id=%s", (event_id,))
            if cur.fetchone():
                cur.close(); _release_conn(conn)
                return jsonify({"ok": True, "gia_processato": event_id})
        # attiva Pro + registra l'evento nella stessa transazione (atomico).
        # RETURNING dice se la riga esiste; l'UPDATE prende il lucchetto della riga, quindi se
        # una cancellazione è in corso aspetta il suo commit e poi non trova più nessuno.
        esiste = False
        if uid is not None:
            cur.execute("UPDATE utenti SET piano='pro' WHERE id=%s RETURNING id", (uid,))
            esiste = cur.fetchone() is not None
        if event_id:
            # account inesistente: l'evento si registra lo stesso (non si elabora due volte),
            # ma con user_id NULL → nessuna associazione personale ricreata.
            cur.execute(
                "INSERT INTO stripe_events (event_id, event_type, user_id) VALUES (%s,%s,%s) ON CONFLICT (event_id) DO NOTHING",
                (event_id, event_type, str(uid) if esiste else None))
        conn.commit(); cur.close(); _release_conn(conn)
        if not esiste:
            # Nel log solo il tipo di evento: niente id, email, cliente Stripe.
            print(f"[stripe webhook] evento per account inesistente ({event_type[:60]}): "
                  "registrato senza utente, nessun piano cambiato")
            return jsonify({"ok": True, "account_inesistente": True})
        # evento funnel: paid (pagamento confermato). Difensivo, fuori dalla transazione critica.
        try:
            import oss
            _meta = obj.get("metadata", {}) or {}
            oss.funnel_write("paid", user_id=int(user_id) if str(user_id).isdigit() else None,
                             email=_meta.get("email"),
                             utm_campaign=_meta.get("utm_campaign"), utm_content=_meta.get("utm_content"))
        except Exception:
            pass
    except Exception as e:
        # NON silenziare: 500 → Stripe riprova l'invio
        try:
            conn.rollback(); _release_conn(conn)
        except Exception:
            pass
        return jsonify({"errore": "elaborazione fallita", "dettaglio": _testo_errore(e)}), 500

    return jsonify({"ok": True, "attivato_pro": user_id})

@bp.route("/v1/feedback", methods=["POST"])
def feedback():
    """AC5 — Pollice su/giù sulla risposta di Sonnet.
    Alimenta log_domande con campo feedback per affinare il prompt."""
    body = request.json or {}
    log_id = body.get("log_id")
    voto = body.get("voto")  # 1 = positivo, -1 = negativo
    nota = body.get("nota", "")
    if not log_id or voto not in (1, -1):
        return jsonify({"errore": "log_id e voto (1/-1) obbligatori"}), 400
    if not DATABASE_URL:
        return jsonify({"ok": True})
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        # aggiunge colonna feedback se non esiste
        cur.execute("""
            ALTER TABLE log_domande
            ADD COLUMN IF NOT EXISTS feedback INTEGER,
            ADD COLUMN IF NOT EXISTS feedback_nota TEXT
        """)
        cur.execute(
            "UPDATE log_domande SET feedback=%s, feedback_nota=%s WHERE id=%s",
            (voto, nota[:200], log_id)
        )
        conn.commit(); cur.close(); _release_conn(conn)
        return jsonify({"ok": True})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500

@bp.route("/v1/supporto", methods=["POST"])
def supporto():
    """Chatbot di supporto in-app. Salva in log_domande con tipo='supporto',
    risponde via Haiku (solo info prodotto reali), supporta la cronologia multi-turno.
    Notifica l'admin via email."""
    # Limite di frequenza (pagine pubbliche, approvato dal revisore 17/12): l'endpoint è
    # pubblico e fa una chiamata AI per messaggio. Limitatore AI condiviso
    # (utils.entro_limite_ai_pubblico) con un budget SEPARATO (prefisso "supporto:"):
    # conta per IP del client letto SOLO dal proxy fidato (utils.ip_client) e, in più, per
    # X-Device-Id; limite per processo = 10 // processi gunicorn (somma <= 10/min).
    # Il controllo è PRIMA di DB, AI ed email.
    if not entro_limite_ai_pubblico("supporto:"):
        return jsonify({"errore": "troppe_richieste",
                        "messaggio": "Hai inviato troppi messaggi al supporto in poco tempo. "
                                     "Aspetta un minuto e riprova."}), 429
    token = request.headers.get("Authorization","").replace("Bearer ","")
    user_id = _utente_da_token(token)
    body = request.json or {}
    testo = body.get("testo","").strip()
    history = body.get("history", [])  # [{ruolo, testo}, ...] per il multi-turno
    if not testo:
        return jsonify({"errore":"testo vuoto"}), 400

    # G2 (controllo 16/12, approvato dal revisore 17/12): il salvataggio NON è più silenzioso.
    # Se fallisce, l'errore finisce in app_logs e all'utente si dice il vero (niente «registrato»).
    # Anonimi: user_id = NULL. La colonna user_id la aggiunge sql/G2_log_domande_user_id.sql.
    salvato = _salva_richiesta_supporto(testo, user_id)

    system_supporto = (
        "Sei l'assistente di supporto di Matter Lab, strumento scientifico per professionisti F&B "
        "(bar, panificazione, pasticceria, gelateria, caffetteria, cucina, vino, birra). "
        "COSA FA MATTER LAB: spiega la scienza del mestiere — oltre 140 fenomeni fisici/chimici con numeri "
        "bersaglio misurabili al banco, decine di tecniche con esecuzione passo-passo, oltre 450 ricette ancorate "
        "a fenomeni e tecniche, un flavor network di 1.530 ingredienti per gli abbinamenti (per analogia "
        "e per contrasto), e una feature foto che riconosce ingredienti e bottiglie suggerendo abbinamenti. "
        "SEZIONI: Scopri (fenomeni), Lezione (percorso guidato), Mappa (atlante), Chiedi (assistente AI). "
        "Il piano Pro è in arrivo e non è ancora attivabile: non indicare prezzi né prove gratuite. "
        "Aiuta l'utente a usare l'app. NON inventare funzioni inesistenti. Se non sai o è un problema "
        "tecnico, dillo con semplicità: cosa succede al messaggio lo scrive il sistema sotto la tua "
        "risposta. Non promettere tempi di risposta e non promettere risposte via email. "
        "Massimo 4 frasi, tono diretto e caldo."
    )
    # costruisci il contesto multi-turno
    conversazione = ""
    for h in history[-6:]:  # ultimi 6 messaggi
        ruolo = "Utente" if h.get("ruolo") == "utente" else "Assistente"
        conversazione += f"{ruolo}: {h.get('testo','')}\n"
    conversazione += f"Utente: {testo}"

    risposta = None
    try:
        resp = _haiku_raw(system_supporto + "\n\n" + conversazione, max_tokens=350)
        if resp:
            risposta = resp
    except Exception:
        pass
    if salvato:
        if user_id:
            # revisore 19/12: nessuna promessa di tempi (l'account ha sempre un'email)
            conferma = ("Il tuo messaggio è stato registrato. Ti risponderemo all'indirizzo email "
                        "del tuo account appena possibile.")
        else:
            # anonimo: nessuna email a cui rispondere, non promettiamo risposte
            conferma = ("Il tuo messaggio è stato registrato. Non hai effettuato l'accesso, "
                        "quindi non abbiamo un tuo indirizzo email: puoi scriverlo in un nuovo "
                        "messaggio oppure accedere al tuo account e scriverci da lì.")
        if not risposta:
            risposta = "Non riesco a rispondere in questo momento. " + conferma
        else:
            risposta = risposta + "\n\n" + conferma
    else:
        avviso = ("Attenzione: per un errore tecnico il tuo messaggio NON è stato registrato. "
                  "Riprova tra qualche minuto.")
        if not risposta:
            risposta = "Non riesco a rispondere in questo momento. " + avviso
        else:
            risposta = risposta + "\n\n" + avviso

    # notifica admin (tu) — arriva subito sulla tua Gmail.
    # G3: tutto il testo che arriva dall'utente è escapato (niente HTML attivo nell'email).
    admin_email = os.environ.get("MATTER_ADMIN_EMAIL", "miclam84@gmail.com")
    _utente_txt = str(user_id) if user_id else "non loggato"
    _stato_txt = "salvata nel pannello" if salvato else "NON salvata (errore registrato in app_logs)"
    _invia_email_resend(
        to=admin_email,
        subject="⚠ Nuova richiesta supporto — Matter",
        body_html=(f"<p><strong>Nuova richiesta di supporto su Matter.</strong></p>"
                   f"<p><strong>Utente:</strong> {_html.escape(_utente_txt)}</p>"
                   f"<p><strong>Stato:</strong> {_html.escape(_stato_txt)}</p>"
                   f"<p><strong>Messaggio:</strong><br>{_html.escape(testo)}</p>"
                   f"<p><a href='/admin/assistenza'>Apri pannello assistenza →</a></p>"),
        body_text=f"Nuova richiesta supporto Matter.\nUtente: {_utente_txt}\nStato: {_stato_txt}\n\n{testo}"
    )

    return jsonify({"risposta": risposta, "salvato": salvato})


def _salva_richiesta_supporto(testo, user_id):
    """Salva la richiesta in log_domande (tipo='supporto'). Ritorna True se salvata.
    Se fallisce: rollback, errore registrato in app_logs (oss.log_write), ritorna False.
    Nessuna DDL qui: la colonna user_id la aggiunge lo script SQL approvato."""
    if not DATABASE_URL:
        return False
    conn = None
    try:
        conn = _get_conn()
        cur = conn.cursor()
        # prima istruzione: se l'account è stato cancellato dopo la verifica del token, il
        # testo (libero, personale) non si salva (revisore 19/12 sera).
        if user_id:
            from auth import id_per_registro
            if id_per_registro(cur, user_id) is None:
                conn.rollback(); cur.close()
                return False
        cur.execute(
            "INSERT INTO log_domande (tipo, domanda, esito, user_id) VALUES (%s,%s,%s,%s)",
            ("supporto", testo[:1000], "ricevuto", str(user_id) if user_id else None))
        conn.commit(); cur.close()
        return True
    except Exception as e:
        if conn is not None:
            try:
                conn.rollback()
            except Exception:
                pass
        _uid_log = int(user_id) if user_id is not None and str(user_id).isdigit() else None  # app_logs.user_id è INTEGER
        oss.log_write("ERROR", "/v1/supporto", _uid_log,
                      f"salvataggio richiesta supporto fallito: {type(e).__name__}: {str(e)[:300]}",
                      traceback.format_exc()[-4000:], None)
        return False
    finally:
        if conn is not None:
            _release_conn(conn)


@bp.route("/v1/founding/posti", methods=["GET"])
def founding_posti():
    """Contatore posti Founding Member: {rimasti, totali}.
    Totali da env FOUNDING_TOTALI (default 100). Rimasti = totali - founding già attivi.
    Difensivo: se il DB non risponde, torna i totali pieni (non blocca la landing)."""
    import os as _os
    try:
        totali = int(_os.environ.get("FOUNDING_TOTALI", "100"))
    except Exception:
        totali = 100
    usati = 0
    if DATABASE_URL:
        try:
            conn = _get_conn(); cur = conn.cursor()
            # conto gli utenti con piano 'founding' (segnato al pagamento del piano founding)
            cur.execute("SELECT COUNT(*) FROM utenti WHERE piano = 'founding'")
            r = cur.fetchone()
            usati = int(r[0]) if r and r[0] else 0
            cur.close(); _release_conn(conn)
        except Exception:
            usati = 0
    rimasti = max(totali - usati, 0)
    return jsonify({"rimasti": rimasti, "totali": totali, "esauriti": rimasti == 0})


# ── HOOK MATTER → GALILEO (predisposto, DISATTIVATO fino a quando Galileo ha Stripe) ──
# Quando un utente Matter vuole "aprire il suo locale", questo avvia una Strategic Run su Galileo.
# NON ATTIVO al lancio: Galileo deve prima avere il billing (Fase 1 roadmap Galileo). Attivare
# mettendo GALILEO_HOOK_ATTIVO=1 su Railway quando Galileo è pronto a incassare.
@bp.route("/v1/matter/galileo-run", methods=["POST"])
def matter_avvia_galileo_run():
    """Predisposto per il futuro: avvia una Strategic Run su Galileo dal contesto Matter.
    DISATTIVATO finché Galileo non ha billing. Ritorna 503 con messaggio finché non è attivo."""
    import os
    if os.environ.get("GALILEO_HOOK_ATTIVO", "0") != "1":
        # Ponte dormiente (#242: il ponte esiste prima del pedaggio). Linguaggio utente: Decisione Strategica.
        return jsonify({
            "attivo": False,
            "coming_soon": True,
            "titolo": "Decisioni Strategiche — in arrivo",
            "messaggio": "Presto Galileo potrà preparare business plan, bandi e analisi di investimento usando il contesto delle tue conversazioni, del tuo Planner e dei tuoi dati. Una Decisione Strategica completa, non una semplice risposta."
        }), 200
    # --- quando attivo (post-lancio, Galileo con Stripe): ---
    body = request.json or {}
    _galileo_url = os.environ.get("GALILEO_URL", "")
    _galileo_secret = os.environ.get("GALILEO_SECRET", "")
    if not _galileo_url or not _galileo_secret:
        return jsonify({"errore": "Galileo non configurato"}), 503
    try:
        import urllib.request as _ur, json as _j
        payload = _j.dumps({
            "contesto": "matter",
            "profilo": body.get("profilo", {}),
            "tipo_run": body.get("tipo_run", "standard"),
        }).encode()
        req = _ur.Request(f"{_galileo_url}/v1/matter/avvia-run", data=payload,
                          headers={"Content-Type": "application/json", "X-Galileo-Secret": _galileo_secret})
        with _ur.urlopen(req, timeout=30) as r:
            return jsonify(_j.loads(r.read().decode()))
    except Exception as e:
        return jsonify({"errore": "Galileo non raggiungibile", "dettaglio": _testo_errore(e)}), 502


@bp.route("/v1/trail/<ingrediente>", methods=["GET"])
def knowledge_trail(ingrediente):
    """KNOWLEDGE TRAIL: percorso di scoperta da un ingrediente (longevità/retention).
    ingrediente -> composto -> affine -> fenomeno -> ricetta. Tappe reali dal grafo."""
    try:
        from db import carica_grafo
        from knowledge_trails import costruisci_trail
        db = carica_grafo()
        tappe = costruisci_trail(db, ingrediente)
        if not tappe:
            return jsonify({"ingrediente": ingrediente, "trail": [],
                            "nota": "Percorso non disponibile per questo ingrediente."})
        return jsonify({"ingrediente": ingrediente, "trail": tappe, "n_tappe": len(tappe)})
    except Exception as e:
        # Onestà dei dati: errore DB/server -> 500, non un 200 con trail vuoto
        # (indistinguibile dal "percorso non disponibile" valido qui sopra).
        return jsonify({"errore": _testo_errore(e), "trail": []}), 500


@bp.route("/v1/cerca", methods=["GET"])
def cerca_universale():
    """RICERCA UNIVERSALE: ricette + ingredienti + fenomeni + tecniche insieme."""
    from flask import request, jsonify
    q = (request.args.get("q") or "").strip()
    if len(q) < 2:
        return jsonify({"query": q, "risultati": [], "nota": "cerca almeno 2 caratteri"})
    # SINONIMI attrezzature/tecniche: il professionista cerca col nome commerciale, il grafo ha quello tecnico
    _SINONIMI = {
        "roner":"sous-vide","bagnomaria termostatico":"sous-vide","termostato":"sous-vide",
        "rotovapor":"rotavapor","rotovap":"rotavapor","evaporatore rotante":"rotavapor",
        "gastrovac":"sottovuoto","sifone":"espuma","isi":"espuma","pacojet":"gelato",
        "bimby":"frullatore","thermomix":"frullatore","abbattitore":"raffreddamento rapido",
        "broccoli di rapa":"friarielli","cima di rapa":"friarielli","yucca":"manioca","cassava":"manioca","gialletti":"finferli","cantarelli":"finferli","chanterelle":"finferli",
    }
    _ql = q.lower().strip()
    if _ql in _SINONIMI:
        q = _SINONIMI[_ql]  # cerco il termine tecnico
    pat = "%" + q + "%"
    # riempitivi italiani: non devono generare match (prima "costolette di maiale" pescava
    # ricette a caso per la parola "di"). Restano fuori dalla tokenizzazione.
    _STOP = {"di","del","della","dei","delle","dello","degli","al","alla","allo","ai","agli","alle",
             "con","e","la","il","lo","le","i","gli","un","una","uno","da","in","su","per","a",
             "the","of","and","with","sui","sul","sulla","nel","nella","alle","ed"}
    parole = [p for p in q.split() if len(p) >= 3 and p.lower() not in _STOP]
    if not parole:
        parole = [p for p in q.split() if len(p) >= 2] or [q]
    def _cond(campo):
        # costruisce "campo ILIKE ? OR campo ILIKE ? ..." per ogni parola + la frase intera
        conds = [f"{campo} ILIKE ?" for _ in parole] + [f"{campo} ILIKE ?"]
        return "(" + " OR ".join(conds) + ")"
    def _params():
        return tuple(f"%{p}%" for p in parole) + (pat,)
    risultati = []
    # schede scienza = fenomeni/tecniche, gia inclusi nei risultati come tipo fenomeno/tecnica
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r, key, idx):
            return r[key] if hasattr(r, "keys") else r[idx]
        # filtro nomi USDA grezzi (inglesi tecnici: "Alcoholic beverage, distilled..." - virgole + parole inglesi)
        def _usda_grezzo(nm):
            if not nm: return True
            low = nm.lower()
            # nomi USDA tipici: hanno virgole multiple + termini inglesi tecnici
            marker_en = ["beverage","distilled","alcoholic","raw","cooked","prepared","unprepared","with salt",
                         "without salt","proof","nfs","ns as to","includes","commercially"]
            if any(m in low for m in marker_en): return True
            if nm.count(",") >= 2: return True  # "x, y, z" stile USDA
            return False
        # PRIORITA 0: EXACT MATCH (chi si chiama ESATTAMENTE come la query viene PRIMO). "gin" -> il gin, non l'olio.
        # Provo anche le varianti singolare/plurale: 'carciofi' deve far emergere il nodo 'carciofo'.
        _exact_names = []
        for _v in _varianti_nome(q):
            _exact_names.append(_v)
        _ph = ",".join("?" for _ in _exact_names)
        # PRIORITA 0.0: PREPARAZIONE a nome esatto (cocktail/piatto). 'Negroni','Margarita' sono
        # preparazioni: la ricetta vera viene PRIMA del nodo-ingrediente vuoto omonimo (prod-negroni),
        # che da solo porterebbe a una scheda vuota. Preferisco i tier verificati (iba/cls/gen).
        _nomi_prep = set()
        try:
            _rp = db.execute(f"SELECT id, nome FROM ricette WHERE LOWER(nome) IN ({_ph})", tuple(n.lower() for n in _exact_names)).fetchall()
            def _tier_prep(rid):
                rid = rid or ""
                for _i,_t in enumerate(("ric-iba","ric-cls","ric-gen")):
                    if rid.startswith(_t): return _i
                return 9
            _rp = sorted(_rp, key=lambda r: _tier_prep(_c(r,"id",0)))
            for r in _rp:
                _rn = _c(r,"nome",1)
                if not _rn: continue
                _nomi_prep.add(_rn.lower())
                if not any(x.get("nome")==_rn and x.get("tipo")=="ricetta" for x in risultati):
                    risultati.append({"tipo":"ricetta","id":_c(r,"id",0),"nome":_rn,"disciplina":""})
        except Exception:
            pass
        rows = db.execute(f"SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto') AND LOWER(name) IN ({_ph}) AND (data->>'solo_motore') IS NULL LIMIT 5", tuple(n.lower() for n in _exact_names)).fetchall()
        for r in rows:
            nm = _c(r,"name",1)
            if _usda_grezzo(nm): continue
            _dd2 = _c(r,"data",2); _dd2 = _dd2 if isinstance(_dd2,dict) else (__import__("json").loads(_dd2) if _dd2 else {})
            _carat = (_dd2.get("caratteristica","") or "")
            _nid = _c(r,"id",0)
            # Niente guscio-cocktail VUOTO in cima se esiste la preparazione omonima (PRIORITA 0.0):
            # porterebbe a una scheda vuota. La ricetta e' il risultato usabile. Un ingrediente vero
            # (ha caratteristica, o non ha ricetta omonima) resta in cima come prima.
            if (not _carat) and str(_nid).startswith("prod") and nm.lower() in _nomi_prep:
                continue
            risultati.append({"tipo":"ingrediente","id":_nid,"nome":nm,"caratteristica":_carat[:70]})
        # PRIORITA 0.3: INGREDIENTE-BASE DA FRASE. "costolette di maiale" -> l'ingrediente 'maiale'.
        # Per ogni parola significativa (saltati i riempitivi) cerco un nodo-ingrediente esatto e lo
        # metto in cima: chi scrive un taglio o un piatto trova l'ingrediente, non solo ricette a caso.
        if len(q.split()) >= 2 and parole:
            _cand_parole = []
            for _w in parole:
                for _v in _varianti_nome(_w):
                    if _v.lower() not in _cand_parole: _cand_parole.append(_v.lower())
            if _cand_parole:
                _ph2 = ",".join("?" for _ in _cand_parole)
                rows = db.execute(f"SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto') AND LOWER(name) IN ({_ph2}) AND (data->>'solo_motore') IS NULL ORDER BY LENGTH(name) ASC LIMIT 4", tuple(_cand_parole)).fetchall()
                for r in rows:
                    nm = _c(r,"name",1)
                    if _usda_grezzo(nm) or any(x.get("nome")==nm for x in risultati): continue
                    _dd2 = _c(r,"data",2); _dd2 = _dd2 if isinstance(_dd2,dict) else (__import__("json").loads(_dd2) if _dd2 else {})
                    risultati.append({"tipo":"ingrediente","id":_c(r,"id",0),"nome":nm,"caratteristica":(_dd2.get("caratteristica","") or "")[:70]})
        # PRIORITA 0.5: nome che INIZIA con la query (gin -> ginepro viene prima di chi ha gin in mezzo)
        rows = db.execute("SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto') AND LOWER(name) LIKE LOWER(?) AND (data->>'solo_motore') IS NULL LIMIT 8", (q+"%",)).fetchall()
        for r in rows:
            nm = _c(r,"name",1)
            if _usda_grezzo(nm) or any(x.get("nome")==nm for x in risultati): continue
            _dd2 = _c(r,"data",2); _dd2 = _dd2 if isinstance(_dd2,dict) else (__import__("json").loads(_dd2) if _dd2 else {})
            risultati.append({"tipo":"ingrediente","id":_c(r,"id",0),"nome":nm,"caratteristica":(_dd2.get("caratteristica","") or "")[:70]})
        # PRIORITA 1: match sulla FRASE INTERA (q completo) - ovunque.
        # INGREDIENTI che contengono la frase intera (priorita: le varieta/cultivar)
        rows = db.execute("SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto') AND name ILIKE ? AND (data->>'solo_motore') IS NULL LIMIT 12", (pat,)).fetchall()
        for r in rows:
            nm = _c(r,"name",1)
            if _usda_grezzo(nm) or any(x.get("nome")==nm for x in risultati): continue
            _dd2 = _c(r,"data",2); _dd2 = _dd2 if isinstance(_dd2,dict) else (__import__("json").loads(_dd2) if _dd2 else {})
            risultati.append({"tipo":"ingrediente","id":_c(r,"id",0),"nome":nm,"caratteristica":(_dd2.get("caratteristica","") or "")[:70]})
        # RICETTE che contengono la frase intera
        rows = db.execute("SELECT id, nome, disciplina FROM ricette WHERE nome ILIKE ? LIMIT 8", (pat,)).fetchall()
        for r in rows:
            risultati.append({"tipo":"ricetta","id":_c(r,"id",0),"nome":_c(r,"nome",1),"disciplina":_c(r,"disciplina",2)})
        # se la frase intera ha gia dato abbastanza, salto le parole singole (evita "san"->croissant)
        _frase_basta = len(risultati) >= 4
        # RICETTE - parole singole SOLO se la frase intera non bastava
        if not _frase_basta:
            rows = db.execute(f"SELECT id, nome, disciplina FROM ricette WHERE {_cond('nome')} LIMIT 8", _params()).fetchall()
            for r in rows:
                risultati.append({"tipo": "ricetta", "id": _c(r,"id",0), "nome": _c(r,"nome",1), "disciplina": _c(r,"disciplina",2)})
        rows = db.execute(f"SELECT id, name FROM nodes WHERE type='Fenomeno' AND {_cond('name')} LIMIT 6", _params()).fetchall()
        for r in rows:
            risultati.append({"tipo": "fenomeno", "id": _c(r,"id",0), "nome": _c(r,"name",1)})
        # INGREDIENTI parole singole (solo se serve)
        rows = db.execute(f"SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto') AND {_cond('name')} AND name NOT LIKE '%%(%%' AND (data->>'solo_motore') IS NULL LIMIT 12", _params()).fetchall() if not _frase_basta else []
        for r in rows:
            nm = _c(r,"name",1)
            if _usda_grezzo(nm) or any(x.get("nome")==nm for x in risultati): continue
            _data = _c(r,"data",2) if (hasattr(r,'keys') or len(r)>2) else None
            _carat = ''
            try:
                import json as _j
                _dd = _data if isinstance(_data, dict) else (_j.loads(_data) if _data else {})
                _carat = _dd.get('caratteristica','') or ''
            except: pass
            risultati.append({"tipo": "ingrediente", "id": _c(r,"id",0), "nome": nm, "caratteristica": _carat[:70]})
        rows = db.execute(f"SELECT id, name FROM nodes WHERE type='Tecnica' AND {_cond('name')} LIMIT 4", _params()).fetchall()
        for r in rows:
            risultati.append({"tipo": "tecnica", "id": _c(r,"id",0), "nome": _c(r,"name",1)})
        # dedup per id
        _visti = set(); _dedup = []
        for x in risultati:
            k = (x["tipo"], x["id"])
            if k not in _visti:
                _visti.add(k); _dedup.append(x)
        risultati = _dedup
    except Exception as e:
        # Onestà dei dati: la ricerca è fallita -> 500, non un 200 che spaccia
        # risultati parziali per una ricerca completa (manca il campo "totale").
        return jsonify({"query": q, "risultati": risultati, "errore": _testo_errore(e)}), 500
    # strato di lettura: nomi ingredienti in EN/ES (solo i risultati tipo 'ingrediente')
    _lang = (request.args.get("lang") or "it").lower()
    if _lang in ("en", "es") and risultati:
        try:
            from routes.criteri import _nomi_tradotti, _descr_tradotti
            _nomi_ing = [r.get("nome") for r in risultati if r.get("tipo") == "ingrediente"]
            _tr = _nomi_tradotti(_nomi_ing, _lang)
            _trd = _descr_tradotti(_nomi_ing, _lang)
            for r in risultati:
                if r.get("tipo") == "ingrediente" and r.get("nome"):
                    _orig = r["nome"]
                    if _trd.get(_orig) and r.get("caratteristica"):
                        r["caratteristica"] = str(_trd[_orig])[:70]
                    if _tr.get(_orig):
                        r["nome"] = _tr[_orig]
        except Exception:
            pass
    return jsonify({"query": q, "risultati": risultati, "totale": len(risultati)})


def _abbina_verificati(ingrediente):
    """VERIFICATI (chiave storica) = affinita' aromatiche: motore IDF base_aromatica sul nodo
    canonico (molecole in comune, col perche). Non sono abbinamenti provati in cucina. Nessuna AI."""
    try:
        from routes.criteri import _base_aromatica, _risolvi_nodo
        from db import connessione as _conn_idf
        with _conn_idf() as _cx:
            _cu = _cx.cursor()
            _canon = _risolvi_nodo(_cu, ingrediente)
            out = []
            if _canon:
                _ab = _base_aromatica(_cu, _canon[0], _canon[1], limit=12)
                # origine dei composti (25/12): solo presentazione, stesso elenco e stesso ordine
                out = [{"ingrediente": a["ingrediente"], "robustezza": a.get("robustezza"), "perche": a.get("perche"),
                        "origine_composti": (a.get("evidenza") or {}).get("origine_composti") or {},
                        "composti_centro_ai": bool((a.get("evidenza") or {}).get("composti_centro_ai"))}
                       for a in _ab]
            _cu.close()
            return out
    except Exception:
        return []


def _abbina_esplorativi(ingrediente, genera):
    """ESPLORATIVI (stima AI). Legge SEMPRE prima la cache abbinamenti_ai.
    genera=False (GET): solo cache, MAI una chiamata AI.
    genera=True (POST esplicito): se la cache e' vuota genera, salva e restituisce.
    Ritorna (lista, nota_errore_o_None)."""
    from db import _get_conn, _release_conn
    conn = None
    try:
        conn = _get_conn(); cur = conn.cursor()
        cur.execute("CREATE TABLE IF NOT EXISTS abbinamenti_ai (ingrediente TEXT, abbinato TEXT, forza TEXT, PRIMARY KEY(ingrediente,abbinato))")
        cur.execute("SELECT abbinato, forza FROM abbinamenti_ai WHERE ingrediente=%s", (ingrediente.lower(),))
        cached = cur.fetchall()
        if cached or not genera:
            conn.commit(); cur.close()
            return [{"ingrediente": r[0], "forza": r[1]} for r in cached], None
        from arricchisci_abbinamenti import genera_abbinamenti_ai
        gen = genera_abbinamenti_ai(ingrediente)
        for g in gen:
            try:
                cur.execute("INSERT INTO abbinamenti_ai (ingrediente,abbinato,forza) VALUES (%s,%s,%s) ON CONFLICT DO NOTHING",
                            (ingrediente.lower(), g["ingrediente"], g["forza"]))
            except Exception:
                pass
        conn.commit(); cur.close()
        return [{"ingrediente": g["ingrediente"], "forza": g["forza"]} for g in gen], None
    except Exception as e:
        return [], _testo_errore(e)
    finally:
        if conn is not None:
            try: conn.rollback()
            except Exception: pass
            _release_conn(conn)


_AVVISO_ABBINA = ("esplorativi = abbinamenti d'uso indicati dall'AI, da provare al banco. "
                  "verificati = affinità aromatiche (molecole in comune, rete Ahn et al. 2011 "
                  "integrata), non abbinamenti provati in cucina.")


@bp.route("/v1/abbina-esteso/<ingrediente>", methods=["GET"])
def abbina_esteso(ingrediente):
    """esplorativi = abbinamenti d'uso indicati dall'AI (gia' in cache), da provare al banco.
    verificati = affinita' aromatiche (molecole in comune, rete Ahn et al. 2011 integrata),
    non abbinamenti provati in cucina. Le chiavi JSON restano queste (compatibilita').
    Pagina pubblica: una semplice apertura (GET) NON chiama mai l'AI. Se gli esplorativi
    non sono ancora in cache, esplorativi_generabili=True e il frontend offre un pulsante
    che fa POST sullo stesso percorso (generazione esplicita, con limite di frequenza).
    I due livelli restano DISTINTI."""
    from flask import jsonify
    risultato = {"ingrediente": ingrediente, "verificati": _abbina_verificati(ingrediente), "esplorativi": []}
    esp, nota = _abbina_esplorativi(ingrediente, genera=False)
    risultato["esplorativi"] = esp
    risultato["esplorativi_generabili"] = (not esp) and nota is None
    if nota:
        risultato["_nota_esplorativi"] = nota
    risultato["_avviso"] = _AVVISO_ABBINA
    return jsonify(risultato)


@bp.route("/v1/abbina-esteso/<ingrediente>", methods=["POST"])
def abbina_esteso_genera(ingrediente):
    """Generazione ESPLICITA degli esplorativi (clic dell'utente). Limite di frequenza per IP
    e per X-Device-Id (stesso budget di /chiedi). Se la cache c'e' gia', nessuna chiamata AI.
    Correzioni 17/12: IP letto solo dal proxy fidato (utils.ip_client, mai la parte di
    X-Forwarded-For scritta dal client) e limite AI per processo (10 // processi gunicorn)."""
    from flask import jsonify
    from utils import _check_rate_limit, entro_limite_ai_pubblico, ip_client
    if not _check_rate_limit(ip_client()):
        return jsonify({"errore": "rate_limit", "messaggio": "Troppe richieste. Attendi un minuto e riprova."}), 429
    # IP (vale) e, in piu', X-Device-Id: cambiare device a ogni richiesta non aggira il conto per IP
    if not entro_limite_ai_pubblico(""):
        return jsonify({"errore": "rate_limit", "messaggio": "Troppe generazioni in poco tempo. Attendi un minuto."}), 429
    risultato = {"ingrediente": ingrediente, "verificati": _abbina_verificati(ingrediente), "esplorativi": []}
    esp, nota = _abbina_esplorativi(ingrediente, genera=True)
    risultato["esplorativi"] = esp
    risultato["esplorativi_generabili"] = False
    if nota:
        risultato["_nota_esplorativi"] = nota
    risultato["_avviso"] = _AVVISO_ABBINA
    return jsonify(risultato)


@bp.route("/admin/aggiungi-ingrediente/<ingrediente>", methods=["GET", "POST"])
def admin_aggiungi_ingrediente(ingrediente):
    """Aggiunge un ingrediente NUOVO al grafo generando i suoi COMPOSTI aromatici (via AI, fatti
    chimici). Poi il grafo trova gli abbinamenti DA SOLO dai composti condivisi. Il modo GIUSTO."""
    from flask import request, jsonify
    import os
    if not _admin_autenticato():
        return jsonify({"errore": "non autorizzato"}), 403
    try:
        from db import carica_grafo
        import importlib, aggiungi_ingrediente
        importlib.reload(aggiungi_ingrediente)
        from aggiungi_ingrediente import genera_composti_ingrediente, aggiungi_al_grafo
        composti = genera_composti_ingrediente(ingrediente)
        if not composti:
            return jsonify({"errore": "AI non ha generato composti, riprova", "ingrediente": ingrediente})
        db = carica_grafo()
        res = aggiungi_al_grafo(db, ingrediente, composti)
        # ora conto quanti abbinamenti EMERGONO dal grafo (ingredienti che condividono i composti)
        import re
        ing_id = res["id"]
        abb = db.execute("""SELECT DISTINCT n3.name FROM edges e1
                            JOIN edges e2 ON e1.to_id = e2.to_id
                            JOIN nodes n3 ON n3.id = e2.from_id
                            WHERE e1.from_id = ? AND e1.relation='contiene_composto'
                            AND e2.relation='contiene_composto' AND n3.type='Ingrediente'
                            AND e2.from_id <> ? LIMIT 30""", (ing_id, ing_id)).fetchall()
        abbinamenti = [(r["name"] if hasattr(r,"keys") else r[0]).replace("_"," ") for r in abb]
        return jsonify({
            "ingrediente": ingrediente,
            "composti_generati": composti,
            "composti_aggiunti": res["composti_aggiunti"],
            "abbinamenti_emersi_dal_grafo": abbinamenti[:20],
            "totale_abbinamenti": len(abbinamenti),
            "nota": "I composti sono fatti chimici (AI). Gli abbinamenti EMERGONO dal grafo (composti condivisi), non sono stime."
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})


@bp.route("/admin/diag-composti", methods=["GET"])
def admin_diag_composti():
    """Diagnostica: come sono nominati i composti nel grafo (per allineare l'aggiunta ingredienti)."""
    from flask import request, jsonify
    import os
    if not _admin_autenticato():
        return jsonify({"errore": "non autorizzato"}), 403
    try:
        from db import carica_grafo
        db = carica_grafo()
        # esempi di composti che contengono 'limon' (limonene)
        rows = db.execute("SELECT id, name FROM nodes WHERE type='Composto' AND (name ILIKE '%limon%' OR name ILIKE '%linal%') LIMIT 10").fetchall()
        composti = [{"id": (r["id"] if hasattr(r,"keys") else r[0]), "name": (r["name"] if hasattr(r,"keys") else r[1])} for r in rows]
        # totale composti
        tot = db.execute("SELECT COUNT(*) FROM nodes WHERE type='Composto'").fetchone()
        totale = tot["count"] if hasattr(tot,"keys") else tot[0]
        return jsonify({"totale_composti": totale, "esempi_limonene_linalolo": composti})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)})


@bp.route("/admin/diag-composti2", methods=["GET"])
def admin_diag_composti2():
    from flask import request, jsonify
    import os
    if not _admin_autenticato():
        return jsonify({"errore": "non autorizzato"}), 403
    out = {}
    try:
        from db import carica_grafo
        db = carica_grafo()
        # primi 15 composti a caso col loro id e name
        rows = db.execute("SELECT id, name FROM nodes WHERE type='Composto' LIMIT 15").fetchall()
        out["esempi"] = [{"id": (r["id"] if hasattr(r,"keys") else r[0]), "name": (r["name"] if hasattr(r,"keys") else r[1])} for r in rows]
    except Exception as e:
        out["errore_esempi"] = _testo_errore(e)
    try:
        from db import carica_grafo
        db = carica_grafo()
        # cerco qualsiasi composto che contenga 'limon' in id o name
        rows = db.execute("SELECT id, name FROM nodes WHERE type='Composto' AND (id ILIKE '%limon%' OR name ILIKE '%limon%') LIMIT 5").fetchall()
        out["limonene_match"] = [{"id": (r["id"] if hasattr(r,"keys") else r[0]), "name": (r["name"] if hasattr(r,"keys") else r[1])} for r in rows]
    except Exception as e:
        out["errore_limon"] = _testo_errore(e)
    return jsonify(out)


@bp.route("/admin/diag-aggancio/<ingrediente>", methods=["GET"])
def admin_diag_aggancio(ingrediente):
    """Diagnostica DEEP: mostra a quali comp_id si collega un ingrediente e se quei comp_id
    sono condivisi con gli ingredienti Ahn (per capire perché gli abbinamenti non emergono)."""
    from flask import request, jsonify
    import os, re
    if not _admin_autenticato():
        return jsonify({"errore": "non autorizzato"}), 403
    out = {"ingrediente": ingrediente}
    try:
        from db import carica_grafo
        db = carica_grafo()
        ing_id = "ai_" + re.sub(r"[^a-z0-9]+", "_", ingrediente.lower()).strip("_")
        # a quali composti è collegato questo ingrediente?
        rows = db.execute("SELECT to_id FROM edges WHERE from_id=? AND relation='contiene_composto'", (ing_id,)).fetchall()
        comp_ids = [(r["to_id"] if hasattr(r,"keys") else r[0]) for r in rows]
        out["comp_ids_ingrediente"] = comp_ids[:15]
        # per il primo composto, quanti ALTRI ingredienti (Prodotto) lo contengono?
        if comp_ids:
            c0 = comp_ids[0]
            rows2 = db.execute("SELECT COUNT(*) FROM edges WHERE to_id=? AND relation='contiene_composto'", (c0,)).fetchall()
            n = (rows2[0]["count"] if hasattr(rows2[0],"keys") else rows2[0][0]) if rows2 else 0
            out["composto_test"] = c0
            out["quanti_ingredienti_lo_contengono"] = n
            # quali ingredienti Prodotto?
            rows3 = db.execute("""SELECT n.name FROM edges e JOIN nodes n ON n.id=e.from_id
                                  WHERE e.to_id=? AND e.relation='contiene_composto' AND n.type='Prodotto' LIMIT 8""", (c0,)).fetchall()
            out["ingredienti_col_composto"] = [(r["name"] if hasattr(r,"keys") else r[0]) for r in rows3]
    except Exception as e:
        out["errore"] = _testo_errore(e)
    return jsonify(out)


@bp.route("/admin/diag-ahn/<ingrediente>", methods=["GET"])
def admin_diag_ahn(ingrediente):
    """Mostra a quali comp_id è collegato un ingrediente AHN (per vedere il formato reale)."""
    from flask import request, jsonify
    import os
    if not _admin_autenticato():
        return jsonify({"errore": "non autorizzato"}), 403
    out = {"ingrediente": ingrediente}
    try:
        from db import carica_grafo
        db = carica_grafo()
        _it_en = {"arancia":"orange","limone":"lemon","pompelmo":"grapefruit","basilico":"basil"}
        nome_en = _it_en.get(ingrediente.lower(), ingrediente.lower())
        # trovo il nodo ahn
        rows = db.execute("SELECT id FROM nodes WHERE type='Prodotto' AND name ILIKE ? LIMIT 1", (nome_en + "%",)).fetchall()
        if not rows:
            out["nota"] = f"ingrediente Ahn '{nome_en}' non trovato"
            return jsonify(out)
        ahn_id = rows[0]["id"] if hasattr(rows[0],"keys") else rows[0][0]
        out["ahn_id"] = ahn_id
        # a quali composti (id + name) è collegato?
        rows2 = db.execute("""SELECT n.id, n.name FROM edges e JOIN nodes n ON n.id=e.to_id
                              WHERE e.from_id=? AND e.relation='contiene_composto' LIMIT 12""", (ahn_id,)).fetchall()
        out["composti_ahn"] = [{"id": (r["id"] if hasattr(r,"keys") else r[0]), "name": (r["name"] if hasattr(r,"keys") else r[1])} for r in rows2]
    except Exception as e:
        out["errore"] = _testo_errore(e)
    return jsonify(out)


@bp.route("/admin/diag-grafo-conta", methods=["GET"])
def admin_diag_grafo_conta():
    """Conta i nodi che vede carica_grafo() - per capire se è il grafo completo o parziale."""
    from flask import request, jsonify
    import os
    if not _admin_autenticato():
        return jsonify({"errore": "non autorizzato"}), 403
    out = {}
    try:
        from db import carica_grafo
        db = carica_grafo()
        for tipo in ["Prodotto", "Composto", "Ingrediente", "Fenomeno"]:
            r = db.execute("SELECT COUNT(*) FROM nodes WHERE type=?", (tipo,)).fetchall()
            out[tipo] = (r[0]["count"] if hasattr(r[0],"keys") else r[0][0]) if r else 0
        # esempi di nomi Prodotto
        rows = db.execute("SELECT id, name FROM nodes WHERE type='Prodotto' LIMIT 8").fetchall()
        out["esempi_prodotto"] = [{"id":(r["id"] if hasattr(r,"keys") else r[0]),"name":(r["name"] if hasattr(r,"keys") else r[1])} for r in rows]
        # cerco basil in QUALSIASI modo
        rows2 = db.execute("SELECT id, name, type FROM nodes WHERE id ILIKE ? OR name ILIKE ? LIMIT 5", ("%basil%","%basil%")).fetchall()
        out["ricerca_basil"] = [{"id":(r["id"] if hasattr(r,"keys") else r[0]),"name":(r["name"] if hasattr(r,"keys") else r[1]),"type":(r["type"] if hasattr(r,"keys") else r[2])} for r in rows2]
    except Exception as e:
        out["errore"] = _testo_errore(e)
    return jsonify(out)


@bp.route("/v1/libro-affiliato", methods=["GET"])
def libro_affiliato():
    """Ritorna il libro di riferimento per una disciplina o fenomeno ('Approfondisci').
    Campi libro.link e libro.url: null se non c'e' un link affiliato valido (vedi affiliati.py)."""
    from flask import request, jsonify
    disciplina = request.args.get("disciplina", "")
    fenomeno = request.args.get("fenomeno", "")
    try:
        from affiliati_libri import libro_per_fenomeno, libro_per_disciplina
        if fenomeno:
            libro = libro_per_fenomeno(fenomeno, disciplina or None)
        else:
            libro = libro_per_disciplina(disciplina)
        if not libro:
            return jsonify({"libro": None})
        # I link li costruisce SOLO affiliati.py: "link" (dp/ASIN) solo per ASIN verificati e
        # con AMAZON_TAG; "url" (ricerca) solo con AMAZON_TAG e AMAZON_LINK_RICERCA_ATTIVI=1.
        # Senza link entrambi i campi sono null e la risposta non porta testo di trasparenza.
        out = {"libro": libro}
        if libro.get("link") or libro.get("url"):
            import affiliati
            out.update(affiliati.campi_trasparenza(request.args.get("lang", "it")))
        return jsonify(out)
    except Exception as e:
        # Onestà dei dati: errore -> 500, non un 200 con libro:None
        # (indistinguibile dal "nessun libro per questa disciplina" valido qui sopra).
        return jsonify({"libro": None, "_err": _testo_errore(e)}), 500


@bp.route("/v1/regole-calcolo", methods=["GET"])
def regole_calcolo_endpoint():
    """C3: le regole dei calcolatori in chiaro, con la fonte, prese dall'unico modulo regole_uniche.
    Le pagine le mostrano da qui: nessun numero di regola riscritto a mano nell'HTML. Niente AI, niente DB."""
    from flask import jsonify
    import regole_uniche
    return jsonify(regole_uniche.descrizione_pubblica())


@bp.route("/v1/motore/panificazione", methods=["POST"])
def motore_panificazione_endpoint():
    """MOTORE OPERATIVO Panificazione Pro: dato l'obiettivo, progetta il processo completo.
    Il differenziatore vs MasterBiga - parte dall'obiettivo, non dagli ingredienti."""
    from flask import request, jsonify
    try:
        d = request.get_json(force=True) or {}
        from motore_panificazione import progetta
        r = progetta(
            tipo=d.get("tipo", "pizza_napoletana"),
            # CAL10: niente int()/float() qui (int troncava 6,5 panetti in 6): li controlla il motore.
            n_panetti=d.get("n_panetti", 6),
            peso_panetto=d.get("peso_panetto", 280),
            metodo=d.get("metodo", "diretto"),
            idratazione=d.get("idratazione"),
            temp_ambiente=d.get("temp_ambiente", 22),
            temp_farina=d.get("temp_farina", 20),
            ore_lievitazione=d.get("ore_lievitazione", 8),
            ora_sfornata=d.get("ora_sfornata", "20:00"),
            temp_finale_voluta=d.get("temp_finale_voluta"),
            lang=d.get("lang", "it"),
            adesso=d.get("adesso"),   # ora locale del telefono (PR planner, CAL03)
        )
        # un valore fuori limite o non numerico (CAL10) è un errore di chi chiama, non del server
        return jsonify(r), (400 if r.get("errore") else 200)
    except (TypeError, ValueError):
        # giro 2: un dato non numerico non è un errore del server
        _m = {"it": "Valori non numerici: controlla panetti, peso, temperature e ore.",
              "en": "Non-numeric values: check dough balls, weight, temperatures and hours.",
              "es": "Valores no numéricos: revisa bollos, peso, temperaturas y horas."}
        return jsonify({"errore": _m.get((d or {}).get("lang"), _m["it"])}), 400
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/motore/panificazione/sbalzo", methods=["POST"])
def motore_sbalzo_endpoint():
    """KILLER FEATURE: ricalcola la timeline per uno sbalzo di temperatura al banco.
    L'utente ha un impasto in corso, la temperatura cambia, Matter ricalibra i tempi."""
    from flask import request, jsonify
    try:
        d = request.get_json(force=True) or {}
        from motore_panificazione import ricalcola_sbalzo
        # giro 2: i valori passano al motore così come arrivano; un dato non numerico -> 400 con messaggio
        r = ricalcola_sbalzo(d.get("temp_originale", 22), d.get("temp_nuova", 22), d.get("ore_rimanenti", 8))
        return jsonify(r), (400 if r.get("errore") else 200)
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/motore/gelato", methods=["POST"])
def motore_gelato_endpoint():
    from flask import request, jsonify
    try:
        d = request.get_json(force=True) or {}
        from motore_gelato import progetta_gelato
        return jsonify(progetta_gelato(d.get("tipo","crema"), int(d.get("quantita_g",1000)), int(d.get("temp_vetrina",-12))))
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/motore/cocktail", methods=["POST"])
def motore_cocktail_endpoint():
    from flask import request, jsonify
    try:
        d = request.get_json(force=True) or {}
        from motore_cocktail import progetta_cocktail
        # CAL10: i valori passano com'erano (niente int() che tronca 90,5 in 90): li controlla il motore.
        return jsonify(progetta_cocktail(d.get("volume_finale_ml", 90), d.get("gradazione_voluta", 22),
                                         d.get("tecnica", "stirred"), d.get("gradazione_ingredienti", 40),
                                         lang=d.get("lang", "it")))
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/motore/caffe", methods=["POST"])
def motore_caffe_endpoint():
    from flask import request, jsonify
    try:
        d = request.get_json(force=True) or {}
        from motore_caffe import progetta_caffe
        return jsonify(progetta_caffe(d.get("metodo","espresso"), int(d.get("dose_g",18))))
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


def _senza_accenti(s):
    """Rimuove gli accenti: 'açaì' -> 'acai', 'perù' -> 'peru'. Per match tolleranti."""
    import unicodedata
    return "".join(c for c in unicodedata.normalize("NFD", s or "") if unicodedata.category(c) != "Mn")


def _varianti_nome(q):
    """Genera varianti di un nome per risolvere plurale/accenti: 'carciofi' -> 'carciofo'.
    Euristica del plurale italiano (-i -> -o/-e/-a; -e -> -a/-o). Usata SOLO come fallback
    dopo il match esatto: ogni candidato viene cercato nel grafo, quindi una variante
    sbagliata semplicemente non trova nulla. Niente falsi positivi."""
    q = (q or "").strip()
    cand = []
    def _add(x):
        x = (x or "").strip()
        if x and x.lower() not in [c.lower() for c in cand]:
            cand.append(x)
    _add(q)
    _add(_senza_accenti(q))
    low = q.lower()
    if low.endswith("i") and len(low) > 3:
        base = q[:-1]
        for suf in ("o", "e", "a"):
            _add(base + suf); _add(_senza_accenti(base + suf))
    elif low.endswith("e") and len(low) > 3:
        base = q[:-1]
        for suf in ("a", "o"):
            _add(base + suf); _add(_senza_accenti(base + suf))
    return cand


def _risolvi_ingrediente(db, q, _c):
    """Trova il nodo Ingrediente/Prodotto per id o nome, tollerante a plurale e accenti.
    Ritorna la riga (id, name, data) o None. 'carciofi' -> nodo 'carciofo'."""
    # 1) match diretto (id o nome, com'era prima)
    rows = db.execute("SELECT id, name, data FROM nodes WHERE (id=? OR LOWER(name)=LOWER(?)) AND type IN ('Ingrediente','Prodotto') LIMIT 1", (q, q)).fetchall()
    if rows:
        return rows[0]
    # 2) varianti singolare/plurale (match esatto sul nome)
    for v in _varianti_nome(q):
        if v.lower() == (q or "").lower():
            continue
        rows = db.execute("SELECT id, name, data FROM nodes WHERE LOWER(name)=LOWER(?) AND type IN ('Ingrediente','Prodotto') LIMIT 1", (v,)).fetchall()
        if rows:
            return rows[0]
    # 3) ultimo fallback tollerante agli accenti: confronto senza accenti sul nodo base piu' corto
    base = _senza_accenti(q).lower()
    if len(base) >= 3:
        rows = db.execute("SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto') AND LOWER(name) LIKE ? AND name NOT LIKE '%%(%%' ORDER BY LENGTH(name) ASC LIMIT 20", (base[:4] + "%",)).fetchall()
        for r in rows:
            nm = _c(r, "name", 1)
            if _senza_accenti(nm).lower() == base:
                return r
    # 4) FRASE -> ingrediente base: "costolette di maiale" / slug "costolette-di-maiale" -> 'maiale'.
    import re as _re
    _STOP = {"di","del","della","dei","delle","dello","degli","al","alla","allo","ai","agli","alle",
             "con","e","la","il","lo","le","i","gli","un","una","uno","da","in","su","per","a","ed",
             "the","of","and","with","sui","sul","sulla","nel","nella"}
    _pezzi = [p for p in _re.split(r"[\s\-_]+", (q or "").lower()) if p]
    _parole = [p for p in _pezzi if len(p) >= 3 and p not in _STOP]
    if len(_pezzi) >= 2 and _parole:
        _cands = []
        for _w in _parole:
            for _v in _varianti_nome(_w):
                if _v.lower() not in _cands: _cands.append(_v.lower())
        if _cands:
            _ph = ",".join("?" for _ in _cands)
            rows = db.execute("SELECT id, name, data FROM nodes WHERE LOWER(name) IN (%s) AND type IN ('Ingrediente','Prodotto') ORDER BY LENGTH(name) ASC LIMIT 1" % _ph, tuple(_cands)).fetchall()
            if rows:
                return rows[0]
    return None


@bp.route("/v1/ingrediente/<ingrediente_id>", methods=["GET"])
def scheda_ingrediente(ingrediente_id):
    """Scheda ingrediente: proprieta' sensoriali, caratteristica, uso, varieta' (figli), con cosa dialoga.
    Per il tap su un ingrediente dai risultati di ricerca. Tollerante a plurale/accenti
    ('carciofi' trova il nodo 'carciofo')."""
    from flask import jsonify
    import json as _j
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r, key, idx): return r[key] if hasattr(r, "keys") else r[idx]
        # trovo per id o per nome, tollerante a plurale e accenti
        r = _risolvi_ingrediente(db, ingrediente_id, _c)
        if not r:
            return jsonify({"errore": "ingrediente non trovato"}), 404
        nid = _c(r,"id",0); nome = _c(r,"name",1); data = _c(r,"data",2)
        dd = data if isinstance(data, dict) else (_j.loads(data) if data else {})
        try:   # categoria di cucina pulita per la riga sotto il nome (la grezza resta in "categoria")
            from categorie_cucina import categoria_cucina_info
            cat_cucina = categoria_cucina_info((nome, dd))
        except Exception:
            cat_cucina = None
        prop = dd.get("proprieta", {})
        # varieta' figlie (stesso genitore o categoria)
        cat = dd.get("categoria")
        varieta = []
        if cat:
            vr = db.execute("SELECT name FROM nodes WHERE type='Ingrediente' AND json_extract(data,'$.categoria')=? AND id!=? LIMIT 12", (cat, nid)).fetchall() if False else []
        # con cosa dialoga: motore IDF base_aromatica (mostra il perche) con fallback agli archi vecchi
        dialoga = []
        dialoga_perche = []
        try:
            from routes.criteri import _base_aromatica, _risolvi_nodo
            from db import connessione as _conn_idf
            with _conn_idf() as _cx:
                _cu = _cx.cursor()
                _canon = _risolvi_nodo(_cu, ingrediente_id) or (nid, nome)
                _ab = _base_aromatica(_cu, _canon[0], _canon[1], limit=8)
                _cu.close()
            dialoga = [a["ingrediente"] for a in _ab]
            dialoga_perche = [{"ingrediente": a["ingrediente"], "perche": a.get("perche"), "robustezza": a.get("robustezza")} for a in _ab]
        except Exception:
            dialoga, dialoga_perche = [], []
        if not dialoga:
            abb = db.execute("SELECT n.name FROM edges e JOIN nodes n ON n.id=e.to_id WHERE e.from_id=? AND e.relation='abbinamento_aromatico' LIMIT 8", (nid,)).fetchall()
            dialoga = [_c(x,"name",0) for x in abb]
        prop_alte = {k: v for k, v in prop.items() if abs(v) >= 4} if prop else {}
        # VARIETA: altri nodi con lo stesso tipo_base (San Marzano, Piennolo... per il pomodoro)
        varieta = []
        try:
            import json as _j2
            dd_self = data if isinstance(data, dict) else (_j2.loads(data) if data else {})
            _mytipo = dd_self.get("tipo_base")
            if _mytipo:
                # filtro DIRETTO per tipo_base (non scorro nodi a caso): prende TUTTE le varieta
                vv = db.execute("""SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                                   AND data->>'tipo_base' = ? AND id != ? LIMIT 60""", (_mytipo, nid)).fetchall()
                _visti_nomi = set([nome.lower()])
                for _r in vv:
                    _dv = _c(_r,"data",2)
                    _dv = _dv if isinstance(_dv, dict) else (_j2.loads(_dv) if _dv else {})
                    _nm = _c(_r,"name",1); _nml = _nm.lower()
                    if _nml in _visti_nomi: continue          # dedup per nome
                    if not _e_vera_varieta(nome, _nm, _dv): continue  # solo cultivar vere (no oli/preparazioni/falsi-match)
                    _visti_nomi.add(_nml)
                    varieta.append({"id": _c(_r,"id",0), "nome": _nm,
                                    "territorio": _dv.get("territorio") or _dv.get("origine") or "",
                                    "regione": _dv.get("regione") or "",
                                    "tutela": _dv.get("tutela") or _dv.get("presidio") or "",
                                    "caratteristica": (_dv.get("caratteristica") or "")[:80],
                                    "_car_i18n": _dv.get("caratteristica_i18n") or {}})
                    if len(varieta) >= 20: break
        except Exception: pass
        _dd_out = data if isinstance(data, dict) else (_j2.loads(data) if data else {})
        # descrittori: default IT, sovrascritti da *_i18n se lingua EN/ES (fallback IT)
        car_out = dd.get("caratteristica","")
        uso_out = dd.get("uso_tipico","")
        # strato di lettura: nomi ingredienti in EN/ES (overlay nome_i18n, fallback IT)
        _lang = (request.args.get("lang") or "it").lower()
        if _lang in ("en", "es"):
            try:
                from routes.criteri import _nomi_tradotti
                _nomi = [nome] + list(dialoga) \
                        + [d.get("ingrediente") for d in dialoga_perche if isinstance(d, dict)] \
                        + [v.get("nome") for v in varieta if isinstance(v, dict)]
                _tr = _nomi_tradotti(_nomi, _lang)
                if _tr:
                    nome = _tr.get(nome, nome)
                    dialoga = [_tr.get(x, x) for x in dialoga]
                    for _d in dialoga_perche:
                        if isinstance(_d, dict) and _d.get("ingrediente"):
                            _d["ingrediente"] = _tr.get(_d["ingrediente"], _d["ingrediente"])
                    for _v in varieta:
                        if isinstance(_v, dict) and _v.get("nome"):
                            _v["nome"] = _tr.get(_v["nome"], _v["nome"])
            except Exception:
                pass
            # descrittori EN/ES dallo stesso nodo (overlay *_i18n, fallback IT)
            try:
                _ci = dd.get("caratteristica_i18n") or {}
                if str(_ci.get(_lang) or "").strip(): car_out = _ci[_lang]
                _ui = dd.get("uso_tipico_i18n") or {}
                if str(_ui.get(_lang) or "").strip(): uso_out = _ui[_lang]
                for _v in varieta:
                    if isinstance(_v, dict):
                        _vi = _v.get("_car_i18n") or {}
                        if str(_vi.get(_lang) or "").strip():
                            _v["caratteristica"] = str(_vi[_lang])[:80]
            except Exception:
                pass
        for _v in varieta:
            if isinstance(_v, dict):
                _v.pop("_car_i18n", None)
        return jsonify({
            "id": nid, "nome": nome,
            "territorio": _dd_out.get("territorio") or "",
            "regione": _dd_out.get("regione") or "",
            "tutela": _dd_out.get("tutela") or "",
            "varieta": varieta,
            "caratteristica": car_out,
            "uso_tipico": uso_out,
            "categoria": cat,
            "categoria_cucina": cat_cucina,
            "origine": dd.get("origine",""),
            "proprieta_principali": prop_alte,
            "dialoga_con": dialoga,
            "dialoga_con_perche": dialoga_perche,
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/nodo-completo/<nodo_id>", methods=["GET"])
def nodo_completo(nodo_id):
    """NODO-PORTALE: tutto di un ingrediente per il pannello del grafo (tap su un nodo).
    Proprieta', operativo, fenomeni collegati, con cosa dialoga, ricette che lo usano, link Composer."""
    from flask import jsonify
    import json as _j
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r, key, idx): return r[key] if hasattr(r, "keys") else r[idx]
        rows = db.execute("SELECT id, name, data FROM nodes WHERE (id=? OR LOWER(name)=LOWER(?)) AND type IN ('Ingrediente','Prodotto') LIMIT 1", (nodo_id, nodo_id)).fetchall()
        if not rows:
            return jsonify({"errore": "nodo non trovato"}), 404
        r = rows[0]
        nid = _c(r,"id",0); nome = _c(r,"name",1); data = _c(r,"data",2)
        dd = data if isinstance(data, dict) else (_j.loads(data) if data else {})
        prop = dd.get("proprieta", {})
        prop_alte = {k: v for k, v in prop.items() if abs(v) >= 4} if prop else {}
        # fenomeni collegati (ogni query a prova di errore: una rotta non azzera tutto)
        fenomeni = []
        try:
            fen = db.execute("""SELECT n2.name FROM edges e JOIN nodes n2 ON n2.id=e.to_id
                                WHERE e.from_id=? AND n2.type='Fenomeno' LIMIT 5""", (nid,)).fetchall()
            fenomeni = [_c(x,"name",0) for x in fen]
        except Exception: pass
        dialoga = []
        try:
            from routes.criteri import _base_aromatica, _risolvi_nodo
            from db import connessione as _conn_idf
            with _conn_idf() as _cxn:
                _cun = _cxn.cursor()
                _cn = _risolvi_nodo(_cun, nome) or (nid, nome)
                _abn = _base_aromatica(_cun, _cn[0], _cn[1], limit=8)
                _cun.close()
            dialoga = [a["ingrediente"] for a in _abn]
        except Exception:
            dialoga = []
        if not dialoga:
            try:
                abb = db.execute("""SELECT n2.name FROM edges e JOIN nodes n2 ON n2.id=e.to_id
                                    WHERE e.from_id=? AND e.relation='abbinamento_aromatico' LIMIT 8""", (nid,)).fetchall()
                dialoga = [_c(x,"name",0) for x in abb]
            except Exception: pass
        ricette = []
        try:
            ric = db.execute("""SELECT DISTINCT nome FROM ricette WHERE LOWER(ingredienti) LIKE LOWER(?) LIMIT 5""", (f"%{nome}%",)).fetchall()
            ricette = [_c(x,"nome",0) for x in ric]
        except Exception: pass
        # VARIETA: altri nodi con lo stesso tipo_base (San Marzano, Piennolo... per il pomodoro)
        varieta = []
        try:
            import json as _j2
            dd_self = data if isinstance(data, dict) else (_j2.loads(data) if data else {})
            _mytipo = dd_self.get("tipo_base")
            if _mytipo:
                # filtro DIRETTO per tipo_base (non scorro nodi a caso): prende TUTTE le varieta
                vv = db.execute("""SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                                   AND data->>'tipo_base' = ? AND id != ? LIMIT 60""", (_mytipo, nid)).fetchall()
                _visti_nomi = set([nome.lower()])
                for _r in vv:
                    _dv = _c(_r,"data",2)
                    _dv = _dv if isinstance(_dv, dict) else (_j2.loads(_dv) if _dv else {})
                    _nm = _c(_r,"name",1); _nml = _nm.lower()
                    if _nml in _visti_nomi: continue          # dedup per nome
                    if not _e_vera_varieta(nome, _nm, _dv): continue  # solo cultivar vere (no oli/preparazioni/falsi-match)
                    _visti_nomi.add(_nml)
                    varieta.append({"id": _c(_r,"id",0), "nome": _nm,
                                    "territorio": _dv.get("territorio") or _dv.get("origine") or "",
                                    "regione": _dv.get("regione") or "",
                                    "tutela": _dv.get("tutela") or _dv.get("presidio") or "",
                                    "caratteristica": (_dv.get("caratteristica") or "")[:80]})
                    if len(varieta) >= 20: break
        except Exception: pass
        _dd_out = data if isinstance(data, dict) else (_j2.loads(data) if data else {})
        car_out = dd.get("caratteristica","")
        uso_out = dd.get("uso_tipico","")
        # strato di lettura: nomi ingredienti in EN/ES (overlay nome_i18n, fallback IT)
        _lang = (request.args.get("lang") or "it").lower()
        if _lang in ("en", "es"):
            try:
                from routes.criteri import _nomi_tradotti
                _nomi = [nome] + list(dialoga) + [v.get("nome") for v in varieta if isinstance(v, dict)]
                _tr = _nomi_tradotti(_nomi, _lang)
                if _tr:
                    nome = _tr.get(nome, nome)
                    dialoga = [_tr.get(x, x) for x in dialoga]
                    for _v in varieta:
                        if isinstance(_v, dict) and _v.get("nome"):
                            _v["nome"] = _tr.get(_v["nome"], _v["nome"])
            except Exception:
                pass
            try:
                _ci = dd.get("caratteristica_i18n") or {}
                if str(_ci.get(_lang) or "").strip(): car_out = _ci[_lang]
                _ui = dd.get("uso_tipico_i18n") or {}
                if str(_ui.get(_lang) or "").strip(): uso_out = _ui[_lang]
            except Exception:
                pass
        return jsonify({
            "id": nid, "nome": nome,
            "territorio": _dd_out.get("territorio") or "",
            "regione": _dd_out.get("regione") or "",
            "tutela": _dd_out.get("tutela") or "",
            "varieta": varieta,
            "caratteristica": car_out,
            "uso_tipico": uso_out,
            "categoria": dd.get("categoria",""),
            "origine": dd.get("origine",""),
            "proprieta_principali": prop_alte,
            "operativo": dd.get("operativo", {}),
            "fenomeni": fenomeni,
            "dialoga_con": dialoga,
            "ricette": ricette,
            "azioni": {"componi": f"/v1/composer/prossimi", "chiedi": "/chiedi"},
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/ingrediente-fenomeni/<nodo_id>", methods=["GET"])
def ingrediente_fenomeni(nodo_id):
    """Vista FENOMENI del grafo: i fenomeni scientifici collegati a un ingrediente (Maillard, pectina...)."""
    from flask import jsonify
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r, key, idx): return r[key] if hasattr(r, "keys") else r[idx]
        rows = db.execute("SELECT id, name FROM nodes WHERE (id=? OR LOWER(name)=LOWER(?)) AND type IN ('Ingrediente','Prodotto') LIMIT 1", (nodo_id, nodo_id)).fetchall()
        if not rows:
            return jsonify({"errore": "non trovato"}), 404
        nid = _c(rows[0],"id",0); nome = _c(rows[0],"name",1)
        fen = []
        try:
            r = db.execute("""SELECT DISTINCT n2.name FROM edges e JOIN nodes n2 ON n2.id=e.to_id
                              WHERE e.from_id=? AND n2.type='Fenomeno' LIMIT 12""", (nid,)).fetchall()
            fen = [_c(x,"name",0) for x in r]
        except Exception: pass
        return jsonify({"centro": nome, "fenomeni": fen, "totale": len(fen)})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/ingrediente-tecniche/<nodo_id>", methods=["GET"])
def ingrediente_tecniche(nodo_id):
    """Vista TECNICHE del grafo: le tecniche applicabili a un ingrediente (dal campo uso_tipico + euristica)."""
    from flask import jsonify
    import json as _j
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r, key, idx): return r[key] if hasattr(r, "keys") else r[idx]
        rows = db.execute("SELECT id, name, data FROM nodes WHERE (id=? OR LOWER(name)=LOWER(?)) AND type IN ('Ingrediente','Prodotto') LIMIT 1", (nodo_id, nodo_id)).fetchall()
        if not rows:
            return jsonify({"errore": "non trovato"}), 404
        nid = _c(rows[0],"id",0); nome = _c(rows[0],"name",1); data = _c(rows[0],"data",2)
        dd = data if isinstance(data, dict) else (_j.loads(data) if data else {})
        # tecniche dal campo uso_tipico + categoria
        tecniche = set()
        uso = (dd.get("uso_tipico","") or "").lower()
        cat = dd.get("categoria","")
        MAPPA_TECNICHE = {
            "griglia":"Grigliatura","forno":"Cottura al forno","frigg":"Frittura","fritto":"Frittura",
            "brasa":"Brasatura","bollit":"Bollitura","lessat":"Lessatura","confit":"Confit",
            "riduzione":"Riduzione","essicca":"Essiccazione","affumica":"Affumicatura","ferment":"Fermentazione",
            "crudo":"Crudo/Marinatura","marina":"Marinatura","risott":"Mantecatura","vellutat":"Vellutata",
            "spuma":"Spuma","gel":"Gelificazione","sciropp":"Sciroppo","salsa":"Salsa"}
        for k, v in MAPPA_TECNICHE.items():
            if k in uso: tecniche.add(v)
        # tecniche tipiche per categoria (se poche)
        if cat == "carne_bovina" and len(tecniche) < 3:
            tecniche.update(["Grigliatura","Brasatura","Scottatura"])
        elif cat == "pesce" and len(tecniche) < 3:
            tecniche.update(["Crudo/Marinatura","Cottura al forno","Scottatura"])
        elif cat in ("verdura","legume") and len(tecniche) < 2:
            tecniche.update(["Bollitura","Saltare in padella"])
        return jsonify({"centro": nome, "tecniche": sorted(tecniche), "totale": len(tecniche)})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/cifra/ingrediente/<nodo_id>", methods=["GET"])
@_coll.richiede_collegamento("sicurezza:leggi")
def cifra_ingrediente(nodo_id):
    """Per CIFRA: dati operativi di un ingrediente per food cost + HACCP in un colpo.
    D0 M0 (25/12): non più aperta. D0 M3: autorizzata dal decoratore unico con l'ambito
    «sicurezza:leggi» (Q5 del revisore): token del collegamento, o la chiave di servizio
    durante il ponte. Senza credenziale 401 «collega Matter»; la sessione di un utente Matter
    non vale."""
    from flask import jsonify
    import json as _j
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r, key, idx): return r[key] if hasattr(r, "keys") else r[idx]
        rows = db.execute("SELECT id, name, data FROM nodes WHERE (id=? OR LOWER(name)=LOWER(?)) AND type IN ('Ingrediente','Prodotto') LIMIT 10", (nodo_id, nodo_id)).fetchall()
        if not rows:
            return jsonify({"errore": "ingrediente non trovato"}), 404
        def _ha_op(row):
            dt = _c(row,"data",2)
            try:
                d2 = dt if isinstance(dt, dict) else (_j.loads(dt) if dt else {})
                return 'operativo' in d2
            except: return False
        rows = sorted(rows, key=_ha_op, reverse=True)
        r = rows[0]
        nome = _c(r,"name",1); data = _c(r,"data",2)
        dd = data if isinstance(data, dict) else (_j.loads(data) if data else {})
        op = dd.get("operativo") or {}
        yld = op.get("yield", 100)
        molt = round(100 / yld, 3) if yld else 1.0
        # Un dato mancante non diventa mai «sicuro»: niente piu' 999 giorni -> verde (23/12).
        from semaforo_haccp import valuta_shelf_life, stato_allergeni
        sl, semaforo, sl_motivo = valuta_shelf_life(op)
        allergeni, all_stato, all_motivo = stato_allergeni(op)
        return jsonify({
            "nome": nome, "yield_perc": yld, "scarto_perc": op.get("scarto_perc", 100-yld),
            "moltiplicatore_costo_reale": molt, "allergeni": allergeni,
            "shelf_life_giorni": sl, "conservazione": op.get("conservazione", ""),
            "semaforo_haccp": semaforo, "stagione": op.get("stagione", ""),
            # campi nuovi, additivi: null quando il dato c'e'
            "shelf_life_motivo": sl_motivo,
            "allergeni_stato": all_stato, "allergeni_motivo": all_motivo,
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


# ═══ SCHEDE SCIENZA — leggono i FENOMENI/TECNICHE reali del grafo (nessun dizionario) ═══
def _pick_lang(v, lang="it"):
    """Se v e' un dict multilingua {it/en/es} ritorna la lingua richiesta (fallback it->en->es->primo).
    Se v e' gia' stringa la ritorna. Altrimenti ''. Cosi' i campi gia' tradotti (es. `scheda`) escono
    nella lingua giusta e quelli IT-piatti restano IT (fallback onesto finche' non tradotti)."""
    if isinstance(v, dict):
        if any(k in v for k in ("it", "en", "es")):
            return str(v.get(lang) or v.get("it") or v.get("en") or v.get("es") or "")
        return ""
    return str(v) if isinstance(v, str) else ""


def _fenomeno_a_scheda(dd, nome, nid, lang="it"):
    from testo_breve import taglia   # taglio a fine frase/parola, mai a metà parola (audit 19/12)
    cs = dd.get("contenuto_strutturato") or {}
    if isinstance(cs, str):
        import json as _j
        try: cs = _j.loads(cs)
        except: cs = {}
    L = lang if lang in ("it", "en", "es") else "it"
    _tr = (dd.get("i18n") or {}).get(L) if L != "it" else None
    _tr = _tr if isinstance(_tr, dict) else {}
    def p(*vals):
        """Prima sorgente non vuota, risolta nella lingua L (sbuccia i dict multilingua)."""
        for v in vals:
            s = _pick_lang(v, L)
            if s and s.strip():
                return s
        return ""
    def pf(campo, *vals):
        """Come p(), ma se il worker ha tradotto 'campo' in i18n[L] usa quella (campi IT-piatti).
        Altrimenti ricade su p() (che sbuccia comunque gli eventuali dict multilingua inline)."""
        t = _tr.get(campo)
        if isinstance(t, str) and t.strip():
            return t
        return p(*vals)
    return {
        "slug": nid, "nome": nome,
        "categoria": dd.get("disciplina") or dd.get("dominio") or cs.get("dominio") or "",
        "numero_bersaglio": dd.get("numero_bersaglio") or dd.get("target") or cs.get("numero_bersaglio") or "",
        "stato_maturita": dd.get("stato_maturita") or "",
        "stato_editoriale": dd.get("stato_editoriale") or "ai_generated",
        "confidenza": (dd.get("provenienza",{}) or {}).get("confidenza") or "",
        "fonti": (dd.get("provenienza",{}) or {}).get("fonti") or [],
        "strati": dd.get("strati") or {},
        "tipo_bersaglio": dd.get("tipo_bersaglio") or "",
        "header_bersaglio": dd.get("header_bersaglio") or "",
        "header_label": dd.get("header_label") or "",
        "target_chips": dd.get("target_chips") or [],
        "scheda": p(dd.get("scheda"), cs.get("spiegazione"), cs.get("principio"), dd.get("risposta_cache_it")),
        "principio": pf("principio", cs.get("principio"), dd.get("principio"), dd.get("scheda")),
        "cosa_sapere": taglia(pf("spiegazione", cs.get("spiegazione"), dd.get("scheda"), cs.get("principio"), dd.get("risposta_cache_it")), 280),
        "punto_critico": p(cs.get("punto_critico"), dd.get("punto_critico"), cs.get("errore_critico")),
        "errori_comuni": pf("errori_comuni", dd.get("errori_comuni"), cs.get("errori_comuni")),
        "esecuzione": pf("esecuzione", dd.get("esecuzione"), cs.get("esecuzione")),
        "strumento": dd.get("strumento") or "",
        "gancio": pf("gancio", dd.get("gancio")),
        "causalita": dd.get("causalita") or None,
        "evidence": dd.get("evidence") or [],
        "esperienza": pf("esperienza", cs.get("esperienza")),
        "livello_accesso": dd.get("livello_accesso") or "",
        "provabile": dd.get("provabile", False),
        "livello_tassonomia": dd.get("livello_tassonomia") or "",
        "is_fenomeno_madre": dd.get("is_fenomeno_madre", False),
        "manifestazione_di": dd.get("manifestazione_di") or "",
        # I 3 LIVELLI (faccio/capisco/approfondisco) - raggruppa i campi per il frontend
        "livelli": {
            "faccio": {
                "il_punto": p(cs.get("punto_critico"), dd.get("punto_critico")),
                "numero_bersaglio": dd.get("numero_bersaglio") or cs.get("numero_bersaglio") or "",
                "cosa_osservare": pf("esperienza", cs.get("esperienza")),
            },
            "capisco": {
                "principio": pf("principio", cs.get("principio"), dd.get("principio")),
                "perche": taglia(pf("spiegazione", cs.get("spiegazione"), dd.get("scheda")), 300),
                "errori_comuni": pf("errori_comuni", dd.get("errori_comuni"), cs.get("errori_comuni")),
            },
            "approfondisco": {
                "causalita": dd.get("causalita") or None,
                "evidence": dd.get("evidence") or [],
                "fonti": (dd.get("provenienza",{}) or {}).get("fonti") or [],
                "strumento": dd.get("strumento") or "",
            },
        },
    }

@bp.route("/v1/scheda-scienza/<slug>", methods=["GET"])
def scheda_scienza(slug):
    """Scheda scienza = il fenomeno/tecnica reale del grafo (legge i FENOMENI, non un dizionario)."""
    from flask import jsonify, request
    import json as _j
    lang = (request.args.get("lang") or "it").strip().lower()
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r, key, idx): return r[key] if hasattr(r, "keys") else r[idx]
        rows = db.execute("SELECT id, name, data FROM nodes WHERE (id=? OR LOWER(name) LIKE LOWER(?)) AND type IN ('Fenomeno','Tecnica') LIMIT 1", (slug, f"%{slug}%")).fetchall()
        if not rows:
            return jsonify({"errore": "scheda non trovata"}), 404
        r = rows[0]
        dd = _c(r,"data",2)
        dd = dd if isinstance(dd, dict) else (_j.loads(dd) if dd else {})
        return jsonify(_fenomeno_a_scheda(dd, _c(r,"name",1), _c(r,"id",0), lang))
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500

@bp.route("/v1/schede-scienza", methods=["GET"])
def schede_scienza_lista():
    """Lista schede scienza = i fenomeni/tecniche reali del grafo."""
    from testo_breve import taglia   # anteprima a fine frase/parola (audit 19/12)
    from flask import jsonify, request
    import json as _j
    _lang = (request.args.get("lang") or "it").strip().lower()
    if _lang not in ("it", "en", "es"):
        _lang = "it"
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r, key, idx): return r[key] if hasattr(r, "keys") else r[idx]
        rows = db.execute("SELECT id, name, data FROM nodes WHERE type IN ('Fenomeno','Tecnica') ORDER BY name LIMIT 500").fetchall()
        schede = []
        for r in rows:
            dd = _c(r,"data",2); dd = dd if isinstance(dd, dict) else (_j.loads(dd) if dd else {})
            cs = dd.get("contenuto_strutturato") or {}
            if isinstance(cs, str):
                try: cs = _j.loads(cs)
                except: cs = {}
            princ = cs.get("principio") or dd.get("principio") or dd.get("scheda") or cs.get("spiegazione") or ""
            # scheda/principio possono essere dict multilingua {it/en/es}: scegli la lingua richiesta
            princ = _pick_lang(princ, _lang)
            schede.append({"slug": _c(r,"id",0), "nome": _c(r,"name",1),
                           "categoria": dd.get("categoria") or dd.get("disciplina") or dd.get("dominio") or "trasversale",
                           "stato_editoriale": dd.get("stato_editoriale") or "",
                           "principio": taglia(princ, 160),
                           "livello_accesso": dd.get("livello_accesso") or "",
                           "provabile": dd.get("provabile", False),
                           "is_fenomeno_madre": dd.get("is_fenomeno_madre", False)})
        return jsonify({"schede": schede, "totale": len(schede)})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/biodiversita/regioni", methods=["GET"])
def biodiversita_regioni():
    """ATLANTE BIODIVERSITA (#200): le varieta raggruppate per regione, coi conteggi DOP/IGP/presidio.
    Alimenta la mappa dell'Italia - il National Geographic di Matter."""
    from flask import jsonify
    import json as _j
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r,k,i): return r[k] if hasattr(r,"keys") else r[i]
        rows = db.execute("""SELECT name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                             AND data->>'regione' IS NOT NULL AND data->>'regione' != ''""").fetchall()
        regioni = {}
        for r in rows:
            dd = _c(r,"data",1); dd = dd if isinstance(dd,dict) else (_j.loads(dd) if dd else {})
            reg = dd.get("regione","").strip()
            if not reg or reg == "varie": continue
            if reg not in regioni:
                regioni[reg] = {"regione": reg, "varieta": 0, "dop": 0, "igp": 0, "presidi": 0, "esempi": []}
            regioni[reg]["varieta"] += 1
            tut = (dd.get("tutela") or "").lower()
            if tut == "dop": regioni[reg]["dop"] += 1
            elif tut == "igp": regioni[reg]["igp"] += 1
            elif tut == "presidio": regioni[reg]["presidi"] += 1
            if len(regioni[reg]["esempi"]) < 6:
                regioni[reg]["esempi"].append(_c(r,"name",0))
        lista = sorted(regioni.values(), key=lambda x: -x["varieta"])
        return jsonify({"regioni": lista, "totale_regioni": len(lista)})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/biodiversita/regione/<regione>", methods=["GET"])
def biodiversita_regione(regione):
    """Le varieta di una regione (per il dettaglio dell'Atlante quando apri Campania, Sicilia...)."""
    from flask import jsonify
    import json as _j
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r,k,i): return r[k] if hasattr(r,"keys") else r[i]
        rows = db.execute("""SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                             AND LOWER(data->>'regione') = LOWER(?)""", (regione,)).fetchall()
        varieta = []
        for r in rows:
            dd = _c(r,"data",2); dd = dd if isinstance(dd,dict) else (_j.loads(dd) if dd else {})
            varieta.append({"id": _c(r,"id",0), "nome": _c(r,"name",1),
                            "territorio": dd.get("territorio",""), "tutela": dd.get("tutela",""),
                            "categoria": dd.get("categoria","")})
        return jsonify({"regione": regione, "varieta": varieta, "totale": len(varieta)})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/biodiversita/aree", methods=["GET"])
def biodiversita_aree():
    """ATLANTE BIODIVERSITA — livello MONDO: le varieta raggruppate per macro-area
    (Africa, Americhe, Asia...), coi conteggi di varieta e paesi. Speculare a
    /v1/biodiversita/regioni ma sull'asse 'area' invece che 'regione', cosi' le
    voci-mondo non inquinano la mappa Italia e viceversa."""
    from flask import jsonify
    import json as _j
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r,k,i): return r[k] if hasattr(r,"keys") else r[i]
        rows = db.execute("""SELECT name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                             AND data->>'area' IS NOT NULL AND data->>'area' != ''""").fetchall()
        aree = {}
        for r in rows:
            dd = _c(r,"data",1); dd = dd if isinstance(dd,dict) else (_j.loads(dd) if dd else {})
            area = (dd.get("area") or "").strip()
            if not area: continue
            if area not in aree:
                aree[area] = {"area": area, "varieta": 0, "paesi": set(), "presidi": 0, "esempi": []}
            aree[area]["varieta"] += 1
            paese = (dd.get("paese") or "").strip()
            if paese: aree[area]["paesi"].add(paese)
            if (dd.get("tutela") or "").lower() == "presidio": aree[area]["presidi"] += 1
            if len(aree[area]["esempi"]) < 6:
                aree[area]["esempi"].append(_c(r,"name",0))
        lista = []
        for a in aree.values():
            a["paesi"] = len(a["paesi"])
            lista.append(a)
        lista.sort(key=lambda x: -x["varieta"])
        return jsonify({"aree": lista, "totale_aree": len(lista)})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/biodiversita/area/<area>", methods=["GET"])
def biodiversita_area(area):
    """Le varieta di una macro-area del mondo (dettaglio quando apri Africa, Americhe...)."""
    from flask import jsonify
    import json as _j
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r,k,i): return r[k] if hasattr(r,"keys") else r[i]
        rows = db.execute("""SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                             AND LOWER(data->>'area') = LOWER(?)""", (area,)).fetchall()
        varieta = []
        for r in rows:
            dd = _c(r,"data",2); dd = dd if isinstance(dd,dict) else (_j.loads(dd) if dd else {})
            varieta.append({"id": _c(r,"id",0), "nome": _c(r,"name",1),
                            "paese": dd.get("paese",""), "territorio": dd.get("territorio",""),
                            "tutela": dd.get("tutela",""), "categoria": dd.get("categoria","")})
        return jsonify({"area": area, "varieta": varieta, "totale": len(varieta)})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/galileo/riconosci-decisione", methods=["POST"])
def galileo_riconosci_decisione():
    """#236: riconosce se una conversazione merita una DECISIONE STRATEGICA (Galileo DI) e la famiglia.
    Galileo riconosce; l'utente decide se avviarla. Ritorna la proposta, non avvia niente."""
    from flask import request, jsonify
    d = request.get_json(force=True) or {}
    testo = (d.get("testo") or d.get("domanda") or "").lower()
    if not testo:
        return jsonify({"merita_decisione": False})
    # le 4 famiglie ufficiali (#240) con i loro segnali
    FAMIGLIE = {
        "Crescita": {"segnali": ["aprire","apro un","apro una","secondo locale","secondo punto","nuovo locale",
                     "nuovo punto","altro locale","food truck","espandere","espansione","export","esportare",
                     "nuova sede","ampliare","ingrandire","franchising","nuova attivita","avviare un","avviare una",
                     "aprire un","aprire una","mettere su","nuovo ristorante","nuova pizzeria","catena"],
                     "cosa": "business plan, analisi di mercato, investimento e tempi"},
        "Finanza": {"segnali": ["mutuo","leasing","finanziamento","prestito","cash flow","liquidita",
                    "banca","investimento","investire","budget","rientrare dei costi","quanto mi costa aprire",
                    "quanto serve per","soldi per","capitale","rata","ammortamento","break even","punto di pareggio"],
                    "cosa": "piano finanziario, cash flow, sostenibilita' e rischi"},
        "Opportunità": {"segnali": ["bando","bandi","invitalia","pnrr","contributo","fondo perduto",
                        "finanziamento europeo","finanziamento regionale","incentivo"],
                        "cosa": "analisi del bando, requisiti, documentazione e fattibilita'"},
        "Decisioni Aziendali": {"segnali": ["cambiare menu","chiudere","assumere","licenziare","cambiare fornitore",
                                "alzare i prezzi","aumentare i prezzi","rinnovare","ristrutturare il locale",
                                "cambiare gestione","conviene","dovrei","vale la pena","e meglio","cambiare orari",
                                "nuovo socio","cedere","vendere l attivita","riposizionare"],
                                "cosa": "analisi d'impatto, scenari, rischi e raccomandazione"},
    }
    for fam, info in FAMIGLIE.items():
        if any(s in testo for s in info["segnali"]):
            return jsonify({
                "merita_decisione": True,
                "famiglia": fam,
                "proposta": f"Questo sembra il tipo di analisi che Galileo può preparare come Decisione Strategica: {info['cosa']}.",
                "cta_continua": "Avvia una Decisione Strategica",
                "cta_resta": "Resta qui, continua a chiedere a Galileo"
            })
    return jsonify({"merita_decisione": False})


@bp.route("/v1/atlante/copertura", methods=["GET"])
def atlante_copertura():
    """INDICE DI COPERTURA (#284): quanto e' completo l'Atlante. Trasforma un difetto in roadmap.
    L'Atlante e' un organismo vivo, non un libro statico."""
    from flask import jsonify
    import json as _j
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r,k,i): return r[k] if hasattr(r,"keys") else r[i]
        rows = db.execute("SELECT data FROM nodes WHERE type IN ('Fenomeno','Tecnica')").fetchall()
        conteggi = {"completa": 0, "in_completamento": 0, "fondamenta": 0, "in_espansione": 0}
        tot = 0
        for r in rows:
            dd = _c(r,"data",0); dd = dd if isinstance(dd,dict) else (_j.loads(dd) if dd else {})
            stato = dd.get("stato_maturita","in_espansione")
            conteggi[stato] = conteggi.get(stato,0)+1
            tot += 1
        complete = conteggi.get("completa",0)
        # COVERAGE PER DISCIPLINA (#335): la dashboard mostra "Panificazione 88%, Cocktail 52%"
        disc = {}
        for r in rows:
            dd = _c(r,"data",0); dd = dd if isinstance(dd,dict) else (_j.loads(dd) if dd else {})
            d = (dd.get("disciplina") or dd.get("dominio") or "Altro").strip() or "Altro"
            if d not in disc: disc[d] = {"totale": 0, "complete": 0}
            disc[d]["totale"] += 1
            score = dd.get("coverage_score", 0)
            if dd.get("stato_editoriale") in ("ai_verified","curated","canon") or score >= 70:
                disc[d]["complete"] += 1
        per_disciplina = [{"disciplina": k, "pct": round(v["complete"]/v["totale"]*100) if v["totale"] else 0,
                           "totale": v["totale"]} for k,v in disc.items() if v["totale"] >= 3]
        per_disciplina.sort(key=lambda x: -x["pct"])
        return jsonify({
            "totale_fenomeni": tot,
            "complete": complete,
            "in_crescita": tot - complete,
            "indice_copertura_pct": round(complete/tot*100) if tot else 0,
            "dettaglio": conteggi,
            "per_disciplina": per_disciplina,
            "messaggio": f"L'Atlante di Matter contiene {tot} fenomeni. {complete} sono schede complete, {tot-complete} sono in crescita. Matter costruisce un'enciclopedia vivente della scienza del mestiere."
        })
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/ingrediente-completo/<nome>", methods=["GET"])
def ingrediente_completo_bus(nome):
    """Knowledge Bus (#325): assembla tutti i Knowledge Layer di un ingrediente in un oggetto unico.
    L'endpoint non conosce USDA/ISMEA/Wikidata: conosce solo il Bus."""
    from flask import jsonify
    import json as _j
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r,k,i): return r[k] if hasattr(r,"keys") else r[i]
        rows = db.execute("""SELECT name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                             AND LOWER(name) LIKE LOWER(?) ORDER BY LENGTH(name) LIMIT 1""", (f"%{nome}%",)).fetchall()
        dd = {}
        nome_reale = nome
        if rows:
            nome_reale = _c(rows[0],"name",0)
            dd = _c(rows[0],"data",1); dd = dd if isinstance(dd,dict) else (_j.loads(dd) if dd else {})
        try:
            import sys
            if "/app" not in sys.path: sys.path.insert(0, "/app")
            from knowledge_bus import knowledge_bus
            return jsonify(knowledge_bus(nome_reale, dd))
        except Exception as _e:
            # fallback: se il modulo bus non c'e', ritorno i dati grafo
            return jsonify({"ingrediente": nome_reale, "knowledge_layers": {"graph": {"proprieta": dd.get("proprieta",{})}}, "_nota": f"bus non caricato: {_testo_errore(_e)}"})
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/v1/context-package", methods=["POST"])
def context_package():
    """Context Package (#329A): il CONTRATTO congelato di cosa Matter invia a Galileo DI.
    Definito ORA anche se Galileo DI e' dormiente - cosi' Matter produce gia' il formato giusto,
    e quando Galileo si sveglia non serve refactor. Formato stabile (#329A)."""
    from flask import request, jsonify
    d = request.get_json(force=True) or {}
    # il contratto: cosa Matter puo' mettere nel pacchetto per una Decisione Strategica
    pkg = {
        "versione_contratto": "1.0",
        "tipo": "context_package",
        # la conversazione corrente (da Galileo Quotidiano / chat)
        "conversazione": d.get("conversazione", []),
        # fonti dal grafo Matter (ricette, schede, ingredienti pertinenti)
        "fonti_matter": d.get("fonti_matter", []),      # [{tipo, id, nome}]
        # fonti da Cifra (costi, magazzino, incassi) - solo se autorizzate
        "fonti_cifra": d.get("fonti_cifra", []),         # [{tipo, valore}]
        # documenti caricati dall'utente (PDF, Excel, bandi, bilanci)
        "documenti": d.get("documenti", []),             # [{nome, tipo, contenuto/url}]
        # fonti che l'utente ha ESCLUSO (checkbox tolti) - trasparenza #238
        "fonti_escluse": d.get("fonti_escluse", []),
        # la famiglia di decisione (Crescita/Finanza/Opportunita/Aziendali)
        "famiglia_decisione": d.get("famiglia_decisione", ""),
        # metadati
        "profilo_locale": d.get("profilo_locale", {}),   # {nome, tipo, citta, coperti...}
    }
    # conteggio per la UI "questa Decisione usera' X conversazioni, Y file..."
    pkg["riepilogo"] = {
        "n_conversazione": len(pkg["conversazione"]),
        "n_fonti_matter": len(pkg["fonti_matter"]),
        "n_fonti_cifra": len(pkg["fonti_cifra"]),
        "n_documenti": len(pkg["documenti"]),
        "n_escluse": len(pkg["fonti_escluse"]),
    }
    return jsonify(pkg)


# Biblioteca Matter: registro libri con Amazon (#317A, #335A)
# "verificato": False per tutti finche' Michele non conferma titolo, edizione e ASIN sulla
# pagina amazon.it. Il link dp/ASIN esce solo con verificato True + AMAZON_TAG (affiliati.py).
_BIBLIO_LIBRI = {
    "on food and cooking": {"autore":"Harold McGee","titolo":"On Food and Cooking","anno":2004,"tier":1,"asin":"0684800012","verificato":False},
    "il cibo e la cucina": {"autore":"Harold McGee","titolo":"Il cibo e la cucina","anno":2019,"tier":1,"asin":"8865207108","verificato":False,
                            "nota_verifica":"CONFLITTO: affiliati_libri.py usa 8865207981 per lo stesso libro; almeno uno e' sbagliato"},
    "modernist bread": {"autore":"Nathan Myhrvold","titolo":"Modernist Bread","anno":2017,"tier":1,"asin":"0982761015","verificato":False},
    "modernist cuisine": {"autore":"Nathan Myhrvold","titolo":"Modernist Cuisine","anno":2011,"tier":1,"asin":"0982761007","verificato":False},
    "hamelman": {"autore":"Jeffrey Hamelman","titolo":"Bread","anno":2004,"tier":2,"asin":"1118132718","verificato":False,
                 "nota_verifica":"ISBN Wiley 2012 (2a ed.), ma l'anno qui e' 2004"},
    "advanced bread and pastry": {"autore":"Michel Suas","titolo":"Advanced Bread and Pastry","anno":2008,"tier":2,"asin":"1418011694","verificato":False,
                                  "nota_verifica":"SBAGLIATO: cifra di controllo ISBN-10 errata; affiliati.py lo rifiuta comunque"},
    "liquid intelligence": {"autore":"Dave Arnold","titolo":"Liquid Intelligence","anno":2014,"tier":2,"asin":"0393089037","verificato":False},
    "the professional chef": {"autore":"CIA","titolo":"The Professional Chef","anno":2011,"tier":2,"asin":"0470421355","verificato":False},
    # Riferimenti canonici di dominio (aggiunti per completare la provenienza dell'Atlante).
    # ASIN omesso dove non verificato: la citazione resta completa, manca solo il link Amazon.
    "fennema": {"autore":"Damodaran & Parkin","titolo":"Fennema's Food Chemistry","anno":2017,"tier":1,"asin":""},
    "principles and practices of winemaking": {"autore":"Boulton, Singleton, Bisson & Kunkee","titolo":"Principles and Practices of Winemaking","anno":1999,"tier":1,"asin":""},
    "craft and science of coffee": {"autore":"Britta Folmer (a cura di)","titolo":"The Craft and Science of Coffee","anno":2017,"tier":1,"asin":""},
    "science of ice cream": {"autore":"Chris Clarke","titolo":"The Science of Ice Cream","anno":2012,"tier":1,"asin":""},
    "los secretos del helado": {"autore":"Angelo Corvitto","titolo":"Los secretos del helado","anno":2011,"tier":2,"asin":""},
    "art of fermentation": {"autore":"Sandor Ellix Katz","titolo":"The Art of Fermentation","anno":2012,"tier":1,"asin":""},
    "how to brew": {"autore":"John Palmer","titolo":"How to Brew","anno":2017,"tier":2,"asin":""},
}

def _pulisci_fonti(fonti_raw):
    """Tiene solo i libri autorevoli, scarta blog/URL/utm. Ritorna oggetti puliti."""
    import affiliati
    puliti = []; visti = set()
    for f in (fonti_raw or []):
        ft = str(f).lower()
        # scarto URL/blog
        if "http" in ft or "utm_" in ft or ".com" in ft or ".it/" in ft: continue
        for chiave, info in _BIBLIO_LIBRI.items():
            if chiave in ft and info["titolo"] not in visti:
                visti.add(info["titolo"])
                # null se: AMAZON_TAG assente, ASIN mancante, non verificato o formato errato
                link = affiliati.amazon_dp_url(info.get("asin", ""), info.get("verificato"))
                puliti.append({"autore":info["autore"],"titolo":info["titolo"],"anno":info["anno"],
                               "tier":info["tier"],"amazon":link})
    return puliti


@bp.route("/v1/scheda/<slug>/biblioteca", methods=["GET"])
def scheda_biblioteca_pub(slug):
    """Biblioteca Matter (#335A): i libri citati dalla scheda, puliti (solo libri, no blog) + Amazon."""
    from flask import jsonify
    import json as _j
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r,k,i): return r[k] if hasattr(r,"keys") else r[i]
        rows = db.execute("""SELECT data FROM nodes WHERE (id=? OR LOWER(name) LIKE LOWER(?))
                             AND type IN ('Fenomeno','Tecnica') LIMIT 1""", (slug, f"%{slug}%")).fetchall()
        if not rows: return jsonify({"libri": []})
        dd = _c(rows[0],"data",0); dd = dd if isinstance(dd,dict) else (_j.loads(dd) if dd else {})
        fonti = dd.get("provenienza",{}).get("fonti",[])
        libri = _pulisci_fonti(fonti)
        out = {"slug": slug, "libri": libri,
               "nota": "Fonti di questa scheda. Approfondisci nella Biblioteca Matter."}
        if any(l.get("amazon") for l in libri):
            import affiliati
            from flask import request as _rq
            out.update(affiliati.campi_trasparenza(_rq.args.get("lang", "it")))
        return jsonify(out)
    except Exception as e:
        return jsonify({"errore": _testo_errore(e), "libri": []}), 500


@bp.route("/v1/ingrediente/<ingrediente_id>/scheda-completa", methods=["GET"])
def scheda_ingrediente_completa(ingrediente_id):
    """Scheda ingrediente ai 8 LIVELLI (decisione prodotto): cos'e, storia, materia, scienza, senso,
    relazioni, mestiere, creazione, narrazione. ONESTA: ogni livello e' marcato pieno/vuoto. Dove manca
    verita verificata (storia, territorio) -> 'da_verificare', NON inventato."""
    from flask import jsonify
    import json as _j
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r, key, idx): return r[key] if hasattr(r, "keys") else r[idx]
        rows = db.execute("SELECT id, name, data FROM nodes WHERE (id=? OR LOWER(name)=LOWER(?)) AND type IN ('Ingrediente','Prodotto') LIMIT 1", (ingrediente_id, ingrediente_id)).fetchall()
        if not rows:
            return jsonify({"errore": "ingrediente non trovato"}), 404
        r = rows[0]
        nid = _c(r,"id",0); nome = _c(r,"name",1); data = _c(r,"data",2)
        dd = data if isinstance(data, dict) else (_j.loads(data) if data else {})
        def pieno(v): return bool(v) and str(v).strip() not in ("", "[]", "{}", "None")
        # EREDITA DAL GEMELLO RICCO: se il nodo generico e' POVERO (es. "olio", "parmigiano") ma esiste un
        # gemello piu specifico e ricco (es. "olio extravergine di oliva", "parmigiano reggiano"), eredito i
        # campi mancanti dal gemello. NON invento - uso dati VERI che gia esistono su un altro nodo.
        _mio_prof = dd.get("proprieta", {}) or {}
        _povero = (len([v for v in _mio_prof.values() if v]) < 5) and not dd.get("caratteristica")
        _ereditato_da = None
        # MAPPING esplicito dei fondamentali generici -> il gemello ricco GIUSTO (verificato a mano, non a caso:
        # "olio" ha 20 oli essenziali gemelli, il giusto e' l'extravergine, non "olio di menta")
        _GEMELLO = {
            "olio":"olio extravergine di oliva", "olio di oliva":"olio extravergine di oliva",
            "parmigiano":"parmigiano reggiano", "farina":"farina 00", "zucchero":"zucchero semolato",
            "sale":"sale fino", "burro":"burro", "latte":"latte intero", "pepe":"pepe nero",
            "aceto":"aceto di vino", "vino":"vino bianco", "pomodoro":"pomodoro",
        }
        if _povero:
            try:
                _mapped = _GEMELLO.get(nome.strip().lower())
                _cand = []
                if _mapped and _mapped != nome.strip().lower():
                    _cand = db.execute("""SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                                          AND LOWER(name)=LOWER(?) AND id != ? LIMIT 3""", (_mapped, nid)).fetchall()
                # se il mapping non ha dato nulla, cerco per similitudine (ma escludo gli oli essenziali/aromi)
                if not _cand:
                    _cand = db.execute("""SELECT id, name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                                      AND LOWER(name) LIKE LOWER(?) AND id != ? AND (data->>'solo_motore') IS NULL
                                      LIMIT 20""", ("%"+nome+"%", nid)).fetchall()
                _best=None; _best_score=-1
                for _cr in _cand:
                    _cdd = _c(_cr,"data",2); _cdd = _cdd if isinstance(_cdd,dict) else (_j.loads(_cdd) if _cdd else {})
                    _score = len([v for v in (_cdd.get("proprieta",{}) or {}).values() if v]) + (3 if _cdd.get("caratteristica") else 0)
                    if _score > _best_score:
                        _best_score=_score; _best=(_c(_cr,"name",0),_cdd)
                if _best and _best_score >= 3:
                    _bnome,_bdd = _best
                    # eredito SOLO i campi che mi mancano
                    if not _mio_prof and _bdd.get("proprieta"): dd["proprieta"]=_bdd["proprieta"]
                    if not dd.get("caratteristica") and _bdd.get("caratteristica"): dd["caratteristica"]=_bdd["caratteristica"]
                    if not dd.get("categoria") and _bdd.get("categoria"): dd["categoria"]=_bdd["categoria"]
                    if not dd.get("origine") and _bdd.get("origine"): dd["origine"]=_bdd["origine"]
                    if not dd.get("nome_scientifico") and _bdd.get("nome_scientifico"): dd["nome_scientifico"]=_bdd["nome_scientifico"]
                    _ereditato_da = _bnome
            except: pass
        # SENSO (profilo sensoriale) - c'e
        prop = dd.get("proprieta", {}) or dd.get("proprieta_principali", {})
        # RELAZIONI col PERCHE - gli abbinamenti stanno sul nodo o sul PADRE AHN (ereditati, come fa /v1/abbina).
        # Se dal nodo diretto e' vuoto, cerco dal padre scientifico (ahn_...) cosi la scheda mostra le relazioni vere.
        def _abbinamenti_da(_id):
            return db.execute("""SELECT n.name, e.data FROM edges e JOIN nodes n ON n.id=e.to_id
                                 WHERE e.from_id=? AND e.relation='abbinamento_aromatico'
                                 AND (n.data->>'solo_motore') IS NULL
                                 ORDER BY (e.data->>'overlap')::float DESC NULLS LAST LIMIT 10""", (_id,)).fetchall()
        abb = _abbinamenti_da(nid)
        if not abb:
            # DUPLICATI: ci sono piu nodi con lo stesso nome (es. basilico vs ahn_hoary_basil). Cerco TUTTI
            # i nodi con questo nome e prendo quello con PIU archi di abbinamento (il nodo "ricco", non il primo a caso).
            try:
                alt = db.execute("""SELECT n.id, COUNT(e.from_id) nc FROM nodes n
                                    LEFT JOIN edges e ON e.from_id=n.id AND e.relation='abbinamento_aromatico'
                                    WHERE LOWER(n.name)=LOWER(?) AND n.type IN ('Ingrediente','Prodotto')
                                    GROUP BY n.id ORDER BY nc DESC LIMIT 1""", (nome,)).fetchall()
                if alt:
                    best_id = _c(alt[0],"id",0)
                    if best_id != nid: abb = _abbinamenti_da(best_id)
            except: pass
        if not abb:
            # ultimo tentativo: il padre Ahn via nome
            padre = dd.get("padre_ahn") or dd.get("padre") or ("ahn_" + nome.strip().lower().replace(" ","_"))
            try: abb = _abbinamenti_da(padre)
            except: abb = []
        dialoga = []
        try:
            from routes.criteri import _base_aromatica, _risolvi_nodo
            from db import connessione as _conn_idf2
            with _conn_idf2() as _cx2:
                _cu2 = _cx2.cursor()
                _cn2 = _risolvi_nodo(_cu2, nome) or (nid, nome)
                _ab2 = _base_aromatica(_cu2, _cn2[0], _cn2[1], limit=8)
                _cu2.close()
            dialoga = [{"ingrediente": a["ingrediente"], "perche": a.get("perche"), "robustezza": a.get("robustezza")} for a in _ab2]
        except Exception:
            dialoga = []
        if not dialoga:
            _visti_rel = set()
            for x in abb:
                nm = _c(x,"name",0)
                if not nm or nm.lower() in _visti_rel: continue
                _visti_rel.add(nm.lower())
                ed = _c(x,"data",1)
                ed = ed if isinstance(ed, dict) else (_j.loads(ed) if ed else {})
                ov = ed.get("overlap") or ed.get("peso")
                dialoga.append({"ingrediente": nm,
                                "overlap": round(ov,0) if ov else None,
                                "perche": ed.get("perche","") or ("condividono composti aromatici" if ov else "")})
            dialoga = dialoga[:8]
        # SCIENZA (fenomeni collegati all'ingrediente dagli archi)
        fen = db.execute("""SELECT DISTINCT n.id, n.name FROM edges e JOIN nodes n ON (n.id=e.to_id OR n.id=e.from_id)
                            WHERE (e.from_id=? OR e.to_id=?) AND n.type='Fenomeno' LIMIT 5""", (nid, nid)).fetchall()
        fenomeni = [{"nome": _c(x,"name",1), "slug": _c(x,"id",0)} for x in fen]
        # VARIETA per tipo_base (come la scheda normale - il campo dd.varieta e vuoto)
        varieta_list = []
        _mytipo = dd.get("tipo_base")
        if _mytipo:
            vv = db.execute("""SELECT name, data FROM nodes WHERE type IN ('Ingrediente','Prodotto')
                               AND data->>'tipo_base' = ? AND id != ? LIMIT 30""", (_mytipo, nid)).fetchall()
            _visti = set([nome.lower()])
            for _r in vv:
                _dv = _c(_r,"data",1); _dv = _dv if isinstance(_dv,dict) else (_j.loads(_dv) if _dv else {})
                if _dv.get("solo_motore"): continue
                _nm = _c(_r,"name",0)
                if _nm.lower() in _visti: continue
                if not _e_vera_varieta(nome, _nm, _dv): continue  # solo cultivar vere (no oli/preparazioni/falsi-match melaleuca)
                _visti.add(_nm.lower())
                varieta_list.append({"nome":_nm,"territorio":_dv.get("territorio","") or _dv.get("regione",""),
                                     "caratteristica":(_dv.get("caratteristica","") or "")[:70]})
        livelli = {
            "cos_e": {"pieno": pieno(dd.get("categoria")),
                      "nome": nome, "nome_scientifico": dd.get("nome_scientifico",""), "categoria": dd.get("categoria",""), "varieta_n": len(varieta_list), "varieta": varieta_list[:12]},
            "storia": {"pieno": pieno(dd.get("origine")) or pieno(dd.get("territorio")),
                       "origine": dd.get("origine","") or "[da verificare]", "territorio": dd.get("territorio","") or "[da verificare]",
                       "regione": dd.get("regione","") or "[da verificare]"},
            "materia": {"pieno": pieno(dd.get("caratteristica")),
                        "caratteristica": dd.get("caratteristica","") or "[da verificare]"},
            "scienza": {"pieno": bool(fenomeni), "fenomeni": fenomeni},
            "senso": {"pieno": pieno(prop), "profilo_sensoriale": prop},
            "relazioni": {"pieno": bool(dialoga), "dialoga_con": dialoga,
                          "nota": "ogni relazione ha il suo perche: i composti aromatici condivisi"},
            "mestiere": {"pieno": pieno(dd.get("uso_tipico")),
                         "uso_tipico": dd.get("uso_tipico","") or "[da verificare]"},
            "creazione": {"pieno": bool(dialoga),
                          "nota": "parti da queste relazioni per creare: le analogie si fondono, i contrasti bilanciano" if dialoga else ""},
            "narrazione": {"pieno": pieno(dd.get("tutela")) or pieno(dd.get("territorio")),
                           "spunto": "la narrazione nasce da storia+territorio+caratteristica (da completare)"},
        }
        # VERIFICATO: un flag che dice se UN UMANO del mestiere ha controllato (non "c'e testo").
        # Di default TUTTO e' non-verificato (il frontend aveva ragione: pieno:true non basta).
        verificato_globale = bool(dd.get("verificato_da_umano"))
        for Lk, Lv in livelli.items():
            Lv["ha_contenuto"] = Lv.pop("pieno", False)  # rinomino: pieno -> ha_contenuto (neutro)
            Lv["verificato"] = verificato_globale  # per ora globale; poi per-livello con la revisione
        con_contenuto = sum(1 for L in livelli.values() if L.get("ha_contenuto"))
        verificati = sum(1 for L in livelli.values() if L.get("verificato"))
        return jsonify({
            "id": nid, "nome": nome,
            "livelli": livelli,
            "ereditato_da": _ereditato_da,  # se valorizzato, i dati vengono dal gemello ricco (onesto)
            "ha_contenuto": f"{con_contenuto}/9 livelli con contenuto",
            "completezza": f"{con_contenuto}/9",
            "verificati": f"{verificati}/9 livelli verificati da un umano",
            "verificato_da_umano": verificato_globale,
            "nota": ("ha_contenuto = c'e del testo. verificato = un umano del mestiere l'ha controllato. "
                     "Il frontend mostra SOLO verificato:true. Finche non verificato, il contenuto e' sospetto.")
        })
    except Exception as e:
        # Onestà dei dati: errore DB/server -> 500, non un 200 col solo "errore"
        # (il "ingrediente non trovato" valido resta 404 qui sopra).
        return jsonify({"errore": _testo_errore(e)}), 500


@bp.route("/admin/ispeziona-nodo-rel/<nome>", methods=["GET"])
def admin_ispeziona_nodo_rel(nome):
    """Debug: come fa abbina a trovare le relazioni del basilico? mostra id, padre, e dove stanno gli archi."""
    from flask import jsonify, request
    import os, json as _j
    if not _admin_autenticato(): return jsonify({"e":"no"}),403
    try:
        from db import carica_grafo
        db = carica_grafo()
        def _c(r,k,i): return r[k] if hasattr(r,"keys") else r[i]
        # il nodo italiano
        rows=db.execute("SELECT id,name,data FROM nodes WHERE LOWER(name)=LOWER(?) AND type IN ('Ingrediente','Prodotto') LIMIT 3",(nome,)).fetchall()
        out=[]
        for r in rows:
            nid=_c(r,"id",0); dd=_c(r,"data",2); dd=dd if isinstance(dd,dict) else _j.loads(dd)
            # quanti archi abbinamento da questo id?
            na=db.execute("SELECT COUNT(*) FROM edges WHERE from_id=? AND relation='abbinamento_aromatico'",(nid,)).fetchall()
            out.append({"id":nid,"chiavi_data":list(dd.keys())[:15],
                        "padre_ahn":dd.get("padre_ahn") or dd.get("padre") or dd.get("ahn_id") or dd.get("parent"),
                        "archi_diretti":_c(na[0],"count",0) if na else 0})
        return jsonify({"nome":nome,"nodi":out})
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)})
