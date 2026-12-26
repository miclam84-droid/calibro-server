# ============================================================
# routes/cifra.py — integrazione Matter→Cifra: ricette, token SSO, sicurezza, quaderno.
# Dipende da: db, auth, cifra_utils, contenuto.
from errori_interni import testo_errore as _testo_errore  # PR errori-generici: errori interni mai al client
from flask import Blueprint, request, jsonify
from db import carica_grafo, _dati, _get_conn, _release_conn
from auth import _utente_da_token, _genera_token
from cifra_utils import _auth_cifra, _stima_costo_categoria, _calcola_profilo_sicurezza
from cifra_utils import chiave_servizio_ok, rifiuto_servizio, bearer_da_richiesta  # D0 M0
from flask import g
import collegamento as _coll  # D0 M3: decoratore unico richiede_collegamento sulle rotte del perimetro
from cifra_utils import (CONTRATTO_VERSIONE, normalizza_ingressi_sicurezza,  # contratto v0, #794
                         testo_ingresso)
from contenuto import _scheda_lang, _numero_bersaglio
from config import DATABASE_URL
import os, json, secrets, hashlib
bp = Blueprint("cifra", __name__)


@bp.route("/v1/quaderno", methods=["GET"])
def quaderno_lista():
    """AC3 — Lista esperimenti salvati dall'utente."""
    token = (request.headers.get("Authorization","").replace("Bearer ","") or
               request.headers.get("X-Token","") or
               (request.json or {}).get("token",""))
    user_id = _utente_da_token(token)
    if not user_id:
        return jsonify({"errore":"autenticazione richiesta"}), 401
    if not DATABASE_URL:
        return jsonify({"esperimenti":[]})
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute("""
            SELECT id, nome, disciplina, ts, ph, brix, abv, ey_perc,
                   temperatura, idratazione, costo_mercato_eur
            FROM esperimenti WHERE user_id=%s ORDER BY ts DESC LIMIT 50
        """, (str(user_id),))
        cols = [d[0] for d in cur.description]
        rows = [dict(zip(cols,[str(v) if v is not None else None for v in r])) for r in cur.fetchall()]
        cur.close(); _release_conn(conn)
        return jsonify({"esperimenti":rows,"totale":len(rows)})
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)}), 500

@bp.route("/v1/quaderno", methods=["POST"])
def quaderno_salva():
    """AC3 — Salva un nuovo esperimento nel quaderno."""
    token = request.headers.get("Authorization","").replace("Bearer ","")
    user_id = _utente_da_token(token)
    if not user_id:
        return jsonify({"errore":"autenticazione richiesta"}), 401
    body = request.json or {}
    nome = body.get("nome","").strip()
    if not nome:
        return jsonify({"errore":"nome esperimento obbligatorio"}), 400
    if not DATABASE_URL:
        return jsonify({"errore":"database non disponibile"}), 503
    conn = None
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        # prima istruzione: l'account esiste ancora? (corsa con la cancellazione, revisore 19/12 sera)
        from auth import blocca_account
        if not blocca_account(cur, user_id):
            conn.rollback(); cur.close(); _release_conn(conn)
            return jsonify({"errore": "sessione non più valida: rifai l'accesso",
                            "codice": "account_non_attivo"}), 401
        cur.execute("""
            INSERT INTO esperimenti
            (nome, disciplina, note, ph, brix, abv, ey_perc, tds_perc,
             temperatura, idratazione, ingredienti, fenomeni,
             costo_mercato_eur, area_mercato, user_id)
            VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
            RETURNING id
        """, (
            nome,
            body.get("disciplina"),
            body.get("note"),
            body.get("ph"), body.get("brix"), body.get("abv"),
            body.get("ey_perc"), body.get("tds_perc"),
            body.get("temperatura"), body.get("idratazione"),
            json.dumps(body.get("ingredienti",[])),
            json.dumps(body.get("fenomeni",[])),
            body.get("costo_mercato_eur"),
            body.get("area_mercato","it"),
            str(user_id)
        ))
        exp_id = cur.fetchone()[0]
        conn.commit(); cur.close(); _release_conn(conn); conn = None
        return jsonify({"id":exp_id,"ok":True})
    except Exception as e:
        # verifica finale #790: chiudere la transazione, altrimenti il lucchetto di
        # blocca_account resta preso e la cancellazione dell'account aspetta per sempre
        if conn is not None:
            try: conn.rollback(); _release_conn(conn)
            except Exception: pass
        return jsonify({"errore":_testo_errore(e)}), 500

@bp.route("/v1/prezzi/<ingrediente>")
def prezzi_ingrediente(ingrediente):
    """Restituisce il prezzo orientativo di mercato per un ingrediente.
    Cerca prima nei nodi Ingrediente del grafo (dataset Matter Lab),
    poi nei nodi Prodotto con costo_mercato_eur popolato."""
    lang = request.args.get("lang","it")
    ing_norm = ingrediente.lower().replace("-"," ")
    if not DATABASE_URL:
        return jsonify({"ingrediente":ingrediente,"prezzi":[]})
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        # Cerca nel dataset proprietario (nodi Ingrediente)
        cur.execute("""
            SELECT id, name, data
            FROM nodes
            WHERE type='Ingrediente'
            AND (lower(name) LIKE lower(%s) OR lower(id) LIKE lower(%s))
            LIMIT 3
        """, (f"%{ing_norm}%", f"%ing-{ing_norm.replace(' ','-')}%"))
        rows = cur.fetchall()
        prezzi = []
        for row in rows:
            d = row[2] if isinstance(row[2], dict) else json.loads(row[2] or "{}")
            params = d.get("parametri_fisici", {})
            # Cerca costo nei parametri fisici del profilo
            costo = d.get("costo_mercato_eur") or params.get("costo_mercato_eur")
            if not costo:
                # Stima da categoria
                cat = d.get("categoria","")
                costo = _stima_costo_categoria(cat)
            prezzi.append({
                "nome": row[1],
                "costo_eur_kg": costo,
                "categoria": d.get("categoria",""),
                "fonte": "Matter Lab / ISMEA orientativo",
                "nota": "Prezzo orientativo di mercato. Per prezzi fornitore reali usa Cifra."
            })
        cur.close(); _release_conn(conn)
        return jsonify({"ingrediente":ingrediente,"prezzi":prezzi})
    except Exception as e:
        return jsonify({"ingrediente":ingrediente,"prezzi":[],"errore":_testo_errore(e)})

@bp.route("/v1/quaderno/<int:exp_id>/costo", methods=["GET","POST"])
def quaderno_calcola_costo(exp_id):
    """Calcola il food/drink cost di un esperimento nel quaderno.

    GET: calcola costo con ingredienti e quantità già salvati
    POST: calcola costo con ingredienti passati nel body
    {
      "ingredienti": [
        {"nome": "bourbon", "quantita_ml": 50},
        {"nome": "lime", "quantita_g": 22}
      ],
      "prezzo_vendita": 12.0  # opzionale
    }
    """
    token = request.headers.get("Authorization","").replace("Bearer ","")
    user_id = _utente_da_token(token)
    if not user_id:
        return jsonify({"errore":"autenticazione richiesta"}), 401

    body = request.json or {}
    ingredienti_input = body.get("ingredienti", [])

    if not DATABASE_URL:
        return jsonify({"errore":"database non disponibile"}), 503

    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()

        # Se GET, leggi ingredienti dall'esperimento salvato
        if request.method == "GET":
            cur.execute("SELECT ingredienti FROM esperimenti WHERE id=%s AND user_id=%s",
                       (exp_id, str(user_id)))
            row = cur.fetchone()
            if not row:
                cur.close(); _release_conn(conn)
                return jsonify({"errore":"esperimento non trovato"}), 404
            ingredienti_input = json.loads(row[0] or "[]")

        # Calcola costo per ogni ingrediente
        dettaglio = []
        costo_totale = 0.0

        for ing in ingredienti_input:
            nome = ing.get("nome","").lower()
            # Quantità — supporta ml, g, cl, oz, pz
            qty_ml = float(ing.get("quantita_ml", ing.get("ml", 0)) or 0)
            qty_g  = float(ing.get("quantita_g",  ing.get("g",  0)) or 0)
            qty_cl = float(ing.get("quantita_cl", ing.get("cl", 0)) or 0)
            qty_oz = float(ing.get("quantita_oz", ing.get("oz", 0)) or 0)
            qty_pz = float(ing.get("quantita_pz", ing.get("pz", 0)) or 0)

            # Normalizza tutto in grammi (approssimazione: 1ml ≈ 1g per liquidi)
            qty_totale_g = qty_g + qty_ml + (qty_cl * 10) + (qty_oz * 28.35) + (qty_pz * 100)

            # Cerca il prezzo nel grafo
            # Match a 3 livelli: (1) id stabile esatto, (2) alias nel data JSONB, (3) LIKE nome (fallback)
            nome_id = f"ing-{nome.replace(' ','-')}"
            cur.execute("""
                SELECT name, data FROM nodes
                WHERE type='Ingrediente'
                AND (
                    lower(id) = lower(%s)
                    OR lower(data->>'aliases') LIKE lower(%s)
                    OR lower(name) LIKE lower(%s)
                    OR lower(id) LIKE lower(%s)
                )
                ORDER BY
                    CASE
                        WHEN lower(id) = lower(%s) THEN 1
                        WHEN lower(data->>'aliases') LIKE lower(%s) THEN 2
                        ELSE 3
                    END
                LIMIT 1
            """, (nome_id, f'%"{nome}"%', f"%{nome}%", f"%{nome_id}%",
                  nome_id, f'%"{nome}"%'))
            ing_row = cur.fetchone()

            costo_eur_kg = 5.0  # default
            fonte = "stima generica"
            categoria = ""
            if ing_row:
                d = ing_row[1] if isinstance(ing_row[1], dict) else json.loads(ing_row[1] or "{}")
                categoria = d.get("categoria","")
                costo_eur_kg = (d.get("costo_mercato_eur") or
                               _stima_costo_categoria(categoria))
                fonte = "Matter Lab / ISMEA orientativo"

            costo_porzione = (qty_totale_g / 1000) * costo_eur_kg
            costo_totale += costo_porzione

            dettaglio.append({
                "ingrediente": nome,
                "quantita_g": round(qty_totale_g, 1),
                "costo_eur_kg": costo_eur_kg,
                "costo_porzione_eur": round(costo_porzione, 3),
                "categoria": categoria,
                "fonte": fonte
            })

        # Food cost percentuale
        prezzo_vendita = float(body.get("prezzo_vendita", 0) or 0)
        food_cost_pct = (costo_totale / prezzo_vendita * 100) if prezzo_vendita > 0 else None

        # Prezzo vendita suggerito a diversi food cost target
        suggeriti = {
            "fc_25pct": round(costo_totale / 0.25, 2),
            "fc_30pct": round(costo_totale / 0.30, 2),
            "fc_33pct": round(costo_totale / 0.33, 2),
        }

        cur.close(); _release_conn(conn)
        return jsonify({
            "exp_id": exp_id,
            "costo_totale_eur": round(costo_totale, 3),
            "dettaglio": dettaglio,
            "food_cost_pct": round(food_cost_pct, 1) if food_cost_pct else None,
            "prezzo_vendita": prezzo_vendita or None,
            "prezzi_vendita_suggeriti": suggeriti,
            "nota": "Prezzi orientativi di mercato. Per prezzi fornitore reali usa Cifra.",
            "fonte": "Matter Lab / ISMEA"
        })
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)}), 500

@bp.route("/v1/ricetta/<int:exp_id>")
@_coll.richiede_collegamento("ricette:leggi")
def ricetta_per_cifra(exp_id):
    """AC4 — API per Cifra: espone la ricetta fisica di un esperimento.
    D0 M3: autorizzata SOLO dal decoratore (token del collegamento con ricette:leggi, oppure la
    via vecchia durante il ponte). L'account è quello del collegamento: una ricetta di un altro
    account dà 404 (D0 v2 §2.11). La sessione di un utente Matter non vale più qui."""
    user_id = g.collegamento["user_id"]
    if not DATABASE_URL:
        return jsonify({"errore":"database non disponibile"}), 503
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute("""
            SELECT id, nome, disciplina, ingredienti, fenomeni,
                   ph, brix, abv, ey_perc, temperatura, idratazione,
                   costo_mercato_eur, area_mercato, ts
            FROM esperimenti WHERE id=%s AND user_id=%s
        """, (exp_id, str(user_id)))
        row = cur.fetchone()
        cur.close(); _release_conn(conn)
        if not row:
            return jsonify({"errore":"esperimento non trovato"}), 404
        cols = [d[0] for d in cur.description] if False else [
            "id","nome","disciplina","ingredienti","fenomeni",
            "ph","brix","abv","ey_perc","temperatura","idratazione",
            "costo_mercato_eur","area_mercato","ts"
        ]
        d = dict(zip(cols, row))
        # ingredienti già in JSONB — pronti per Cifra
        return jsonify({
            "id": d["id"],
            "nome": d["nome"],
            "disciplina": d["disciplina"],
            "ingredienti": d["ingredienti"] or [],
            "misure_fisiche": {
                "ph": d["ph"], "brix": d["brix"], "abv": d["abv"],
                "ey_perc": d["ey_perc"], "temperatura": d["temperatura"],
                "idratazione": d["idratazione"]
            },
            "fenomeni": d["fenomeni"] or [],
            "costo_mercato_eur": d["costo_mercato_eur"],
            "area_mercato": d["area_mercato"],
            "ts": str(d["ts"]),
            "nota": "Matter possiede la fisica. Cifra applica i prezzi reali del fornitore."
        })
    except Exception as e:
        return jsonify({"errore":_testo_errore(e)}), 500

# PULIZIA: era "/v1/ricette" — lo STESSO path di api.py (lista ricette del corpus). api_bp e'
# registrato PRIMA di cifra_bp in app.py, quindi questo endpoint era IRRAGGIUNGIBILE: Cifra
# chiedeva gli esperimenti dell'utente e riceveva la lista del corpus. Spostato sotto /v1/cifra/.
@bp.route("/v1/cifra/ricette", strict_slashes=False)
@_coll.richiede_collegamento("ricette:leggi")
def ricette_per_cifra():
    """Lista ricette (esperimenti) dell'utente — endpoint Cifra.
    D0 M3: token del collegamento (ricette:leggi) o via vecchia durante il ponte (decoratore).
    Restituisce solo id, nome, disciplina — Cifra chiede i dettagli per ID."""
    user_id = g.collegamento["user_id"]
    if not DATABASE_URL:
        return jsonify({"errore":"database non disponibile"}), 503
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute("""
            SELECT id, nome, disciplina, ts
            FROM esperimenti WHERE user_id=%s ORDER BY ts DESC
        """, (str(user_id),))
        rows = cur.fetchall()
        cur.close(); _release_conn(conn)
        return jsonify([{
            "id": r[0],
            "nome": r[1],
            "disciplina": r[2],
            "ts": str(r[3])
        } for r in rows])
    except Exception as e:
        return jsonify({"errore": _testo_errore(e)}), 500

# ── Contratto matter-cifra/v0, parte A (bozza 25/12): versione, errori, ingressi ──────────
# Valgono per le tre rotte di sicurezza qui sotto (perimetro della #794).
# Δ1: intestazione X-Matter-Contratto su ogni risposta (errori compresi) e campo «contratto».
# Δ4: ingressi non validi -> 400 «ingresso_non_valido» (prima: 500 con float("abc")).
# Δ5: errori con «codice» di lista chiusa; nei 500 testo generico + «rif», mai str(e).
_MSG_ERRORE = {
    "autenticazione_richiesta": {"it": "Autenticazione richiesta.", "en": "Authentication required.",
                                 "es": "Autenticación requerida."},
    "non_trovato": {"it": "Non trovato in Matter.", "en": "Not found in Matter.",
                    "es": "No encontrado en Matter."},
    "servizio_non_disponibile": {"it": "Servizio non disponibile. Riprova tra poco.",
                                 "en": "Service unavailable. Please try again shortly.",
                                 "es": "Servicio no disponible. Inténtalo de nuevo en breve."},
    "errore_interno": {"it": "Si è verificato un problema interno. Riprova tra poco. Codice di riferimento: {rif}",
                       "en": "An internal problem occurred. Please try again shortly. Reference code: {rif}",
                       "es": "Se ha producido un problema interno. Inténtalo de nuevo en breve. Código de referencia: {rif}"},
}
_STATO_ERRORE = {"ingresso_non_valido": 400, "autenticazione_richiesta": 401, "non_trovato": 404,
                 "servizio_non_disponibile": 503, "errore_interno": 500}


def _lingua_contratto():
    for v in (request.args.get("lang"), request.args.get("lingua"),
              (request.headers.get("Accept-Language") or "")[:2]):
        v = (v or "").strip().lower()[:2]
        if v in ("it", "en", "es"):
            return v
    return "it"


def _json_contratto(payload, stato=200):
    """jsonify + versione del contratto nel corpo (se oggetto) e nell'intestazione."""
    if isinstance(payload, dict):
        payload = dict(payload, contratto=CONTRATTO_VERSIONE)
    r = jsonify(payload)
    r.status_code = stato
    r.headers["X-Matter-Contratto"] = CONTRATTO_VERSIONE
    return r


def _errore_contratto(codice, testo=None, exc=None):
    lang = _lingua_contratto()
    rif = None
    if codice == "errore_interno":
        import logging
        rif = secrets.token_hex(4).upper()
        logging.getLogger("matter.errori").error(
            "rif=%s rotta=%s eccezione=%s", rif, request.path, type(exc).__name__ if exc else "-",
            exc_info=exc is not None)
    if testo is None:
        testo = _MSG_ERRORE[codice][lang].format(rif=rif)
    return _json_contratto({"errore": testo, "codice": codice, "rif": rif}, _STATO_ERRORE[codice])


@bp.route("/v1/sicurezza", methods=["POST", "GET"], strict_slashes=False)
@_coll.richiede_collegamento("sicurezza:leggi")
def sicurezza_stateless():
    """SEC15 — Endpoint stateless per Cifra.
    Restituisce il profilo di sicurezza da parametri in input, senza che la ricetta esista su Matter.
    CONTENIMENTO 19/12: valutabile=false, nessuna durata (shelf_life_giorni=null),
    flag_rischio="non_valutabile", metodo_conservazione=null. Vedi cifra_utils.
    Contratto matter-cifra/v0 (25/12): aw, pH e temperatura solo in eco; ingressi non validi -> 400.
    Auth (D0 M3): decoratore richiede_collegamento("sicurezza:leggi"): token del collegamento, o
    la chiave di servizio durante il ponte (senza X-User-Email).
    Tollerante: accetta slash finale e GET (parametri via query string) oltre a POST.
    """
    lang = _lingua_contratto()
    try:
        if request.method == "GET":
            body = request.args.to_dict()
        else:
            body = request.get_json(silent=True)
            if body is None and not request.get_data():
                body = {}
            if not isinstance(body, dict):
                return _errore_contratto("ingresso_non_valido", testo_ingresso("corpo", lang))
        val, err = normalizza_ingressi_sicurezza(body, lang)
        if err:
            return _errore_contratto("ingresso_non_valido", err)
        nome       = body.get("nome")
        disciplina = body.get("disciplina")
        # Cifra manda "temperatura"; l'API interna usa "temperatura_conservazione_c". Accetta entrambi.
        # Contenimento 19/12: temperatura assente resta None (prima diventava 4 °C).
        temperatura = val["temperatura_conservazione_c"]
        if temperatura is None:
            temperatura = val["temperatura"]
        ingredienti = body.get("ingredienti", [])  # lista [{nome, quantita_g}] — non usata nel calcolo

        profilo = _calcola_profilo_sicurezza(
            ph=val["ph"], brix=val["brix"], aw=val["aw"], idratazione=val["idratazione"],
            temperatura=temperatura, nome=nome, disciplina=disciplina
        )
        profilo["nome"] = nome
        profilo["disciplina"] = disciplina
        profilo["ingredienti_ricevuti"] = len(ingredienti) if isinstance(ingredienti, list) else 0
        return _json_contratto(profilo)
    except Exception as e:
        return _errore_contratto("errore_interno", exc=e)

@bp.route("/v1/sicurezza/batch", methods=["POST"], strict_slashes=False)
@_coll.richiede_collegamento("sicurezza:leggi", articoli=_coll.articoli_batch)
def sicurezza_batch():
    """SEC16 — Profilo sicurezza per una LISTA di articoli in UNA sola chiamata.
    Risolve l'N+1 del magazzino Cifra (prima: una chiamata per articolo → timeout di pagina).
    Auth (D0 M3): come /v1/sicurezza; peso = numero di articoli (massimo 200, oltre 400) contato
    dal decoratore PRIMA del calcolo (collegamento.articoli_batch).
    Body (due forme accettate):
      {"disciplina": "bakery", "nomi": ["Panna fresca", "Lievito madre", "Cornetto"]}
      {"disciplina": "bakery", "articoli": [{"nome": "Panna fresca", "ph": 6.5, "aw": 0.98, "temperatura": 4}, ...]}
    CONTENIMENTO 19/12: nessuna durata ne' rischio per nessun articolo (valutabile=false),
    con o senza parametri fisici; vedi cifra_utils._calcola_profilo_sicurezza.
    Contratto v0: un articolo non valido rende 400 tutta la richiesta (nessun profilo parziale).
    Risposta: {"contratto", "profili": {"Panna fresca": {<schema sicurezza>}, ...}, "totale": N}
    """
    lang = _lingua_contratto()
    try:
        body = request.get_json(silent=True)
        if body is None and not request.get_data():
            body = {}
        if not isinstance(body, dict):
            return _errore_contratto("ingresso_non_valido", testo_ingresso("corpo", lang))
        disciplina = body.get("disciplina")
        articoli = body.get("articoli") or []
        nomi = body.get("nomi") or []
        for campo, v in (("articoli", articoli), ("nomi", nomi)):
            if not isinstance(v, list):
                return _errore_contratto("ingresso_non_valido", testo_ingresso("lista", lang, campo))
        if disciplina is not None and not isinstance(disciplina, str):
            return _errore_contratto("ingresso_non_valido", testo_ingresso("non_testo", lang, "disciplina"))
        # se arrivano solo nomi, trattali come articoli senza parametri fisici
        if nomi and not articoli:
            articoli = nomi

        profili = {}
        for art in articoli:
            if isinstance(art, str):
                art = {"nome": art}
            if not isinstance(art, dict):
                return _errore_contratto("ingresso_non_valido", testo_ingresso("articolo", lang))
            val, err = normalizza_ingressi_sicurezza(art, lang)
            if err:
                nome_art = art.get("nome") if isinstance(art.get("nome"), str) else "?"
                return _errore_contratto("ingresso_non_valido", "%s: %s" % (nome_art, err))
            nome = (art.get("nome") or "").strip()
            if not nome:
                continue
            temp = val["temperatura_conservazione_c"]
            if temp is None:
                temp = val["temperatura"]
            disc = art.get("disciplina", disciplina)
            p = _calcola_profilo_sicurezza(
                ph=val["ph"], brix=val["brix"], aw=val["aw"],
                idratazione=val["idratazione"], temperatura=temp,
                nome=nome, disciplina=disc
            )
            p["nome"] = nome
            p["disciplina"] = disc
            p["contratto"] = CONTRATTO_VERSIONE
            profili[nome] = p

        return _json_contratto({"profili": profili, "totale": len(profili)})
    except Exception as e:
        return _errore_contratto("errore_interno", exc=e)

@bp.route("/v1/ricetta/<int:exp_id>/sicurezza", strict_slashes=False)
@_coll.richiede_collegamento("ricette:leggi")
def ricetta_sicurezza(exp_id):
    """SEC14 — Profilo di sicurezza alimentare di un esperimento.
    D0 M3: token del collegamento (ricette:leggi) o via vecchia durante il ponte (decoratore).
    Formato concordato con Cifra (tutti i campi nullable).
    CONTENIMENTO 19/12: valutabile=false, shelf_life_giorni=null, flag_rischio="non_valutabile".
    Contratto v0: pH e temperatura sono quelli salvati dall'utente (eco), aw sempre null."""
    user_id = g.collegamento["user_id"]
    if not DATABASE_URL:
        return _errore_contratto("servizio_non_disponibile")
    try:
        import psycopg2
        conn = _get_conn()
        cur = conn.cursor()
        cur.execute("""
            SELECT id, nome, disciplina, ph, brix, abv,
                   temperatura, idratazione, ingredienti, fenomeni
            FROM esperimenti WHERE id=%s AND user_id=%s
        """, (exp_id, str(user_id)))
        row = cur.fetchone()
        cur.close(); _release_conn(conn)
        if not row:
            return _errore_contratto("non_trovato")

        (rid, nome, disc, ph, brix, abv,
         temp, idratazione, ingredienti, fenomeni) = row

        profilo = _calcola_profilo_sicurezza(
            ph=ph, brix=brix, aw=None, idratazione=idratazione,
            temperatura=float(temp) if temp is not None else None,  # 0 °C resta 0
            nome=nome, disciplina=disc
        )
        profilo["id"] = rid
        profilo["nome"] = nome
        profilo["disciplina"] = disc
        return _json_contratto(profilo)
    except Exception as e:
        return _errore_contratto("errore_interno", exc=e)

# ── SSO Matter → Cifra (D0 M0, 25/12) ─────────────────────────────────────────────────────
# Prima: token uuid4 salvato IN CHIARO con l'email; deep_link con matter_token e matter_email
# nell'indirizzo (e il vecchio dominio di Cifra scritto nel codice); verify in GET con il token
# nell'indirizzo, chiave confrontata con «!=», lettura e «brucia» in due passi (due verify
# contemporanee potevano essere valide entrambe); verify restituiva l'email.
# Ora:
#   - token di 256 bit (secrets.token_urlsafe(32)); in database SOLO lo sha256 (colonna token);
#   - nessun deep_link e nessuna email in nessuna risposta o indirizzo: il token si passa a
#     Cifra nel corpo di una POST, mai in un URL (addendum D0, punto 2);
#   - verify SOLO in POST, token nel corpo JSON; GET risponde 405 e, se l'indirizzo contiene un
#     token, lo brucia (una credenziale finita in un URL si considera compromessa);
#   - «brucia» atomico: UNA sola UPDATE … WHERE used=FALSE AND non scaduto … RETURNING;
#   - chiave di servizio a tempo costante; 401 senza credenziale valida, 403 con la sessione
#     di un utente Matter (autenticato ma non è il servizio).
# La tabella sso_tokens resta com'è (nessuna modifica di schema): l'email rimane SOLO lì, lato
# server, perché la cancellazione dell'account trova le righe per email. Fine con M4 (410).
_SSO_DURATA_MINUTI = 15


def _sha256(testo):
    return hashlib.sha256(testo.encode("utf-8")).hexdigest()


@bp.route("/v1/token/generate", methods=["POST"])
def token_generate():
    """Genera un token monouso per SSO Matter → Cifra.
    Autenticato con token sessione Matter (utente loggato).
    Body: {ricetta_id} (facoltativo)
    Returns: {token, expires_at} — niente email, niente deep_link (D0 M0).
    """
    user_id = _utente_da_token(bearer_da_richiesta())
    if not user_id:
        return jsonify({"errore": "non autenticato"}), 401

    data = request.get_json(silent=True) or {}
    ricetta_id = data.get("ricetta_id")

    token = secrets.token_urlsafe(32)          # 256 bit

    conn = None
    try:
        import datetime
        conn = _get_conn()
        cur = conn.cursor()
        # email dall'utente AUTENTICATO, mai dal body: prima chiunque poteva generare
        # un link identità Cifra per l'email di un altro (spoofing SSO).
        # Prima istruzione, con lucchetto fino al commit (verifica finale #790): con la
        # cancellazione in corso si aspetta e poi la riga non c'è → nessuna email in sso_tokens.
        cur.execute("SELECT email FROM utenti WHERE id=%s FOR KEY SHARE", (user_id,))
        _row_em = cur.fetchone()
        email = (_row_em[0] if _row_em and _row_em[0] else "").strip().lower()
        if not email:
            cur.close(); _release_conn(conn)
            return jsonify({"errore": "account non disponibile"}), 409
        # Crea tabella se non esiste
        cur.execute("""
            CREATE TABLE IF NOT EXISTS sso_tokens (
                token TEXT PRIMARY KEY,
                email TEXT NOT NULL,
                ricetta_id INTEGER,
                expires_at TIMESTAMP NOT NULL,
                used BOOLEAN DEFAULT FALSE,
                created_at TIMESTAMP DEFAULT NOW()
            )
        """)
        expires_at = datetime.datetime.utcnow() + datetime.timedelta(minutes=_SSO_DURATA_MINUTI)
        cur.execute(
            "INSERT INTO sso_tokens (token, email, ricetta_id, expires_at) VALUES (%s, %s, %s, %s)",
            (_sha256(token), email, ricetta_id, expires_at)     # D0 M0: solo lo sha256
        )
        conn.commit()
        cur.close()
        _release_conn(conn); conn = None
        r = jsonify({"token": token, "expires_at": expires_at.isoformat() + "Z"})
        r.headers["Cache-Control"] = "no-store"
        return r
    except Exception as e:
        if conn is not None:            # niente lucchetto lasciato preso (verifica finale #790)
            try: conn.rollback(); _release_conn(conn)
            except Exception: pass
        return jsonify({"errore": _testo_errore(e)}), 500


def _brucia_sso(token_chiaro):
    """«Brucia» atomico: una sola UPDATE. Restituisce (trovato, ricetta_id).
    Due verify contemporanee dello stesso token: Postgres serializza le due UPDATE sulla riga,
    la seconda rilegge used=TRUE e non aggiorna niente → una sola valida."""
    import datetime
    conn = _get_conn()
    try:
        cur = conn.cursor()
        cur.execute(
            "UPDATE sso_tokens SET used=TRUE "
            "WHERE token=%s AND used=FALSE AND expires_at > %s RETURNING ricetta_id",
            (_sha256(token_chiaro), datetime.datetime.utcnow()))
        row = cur.fetchone()
        conn.commit()
        cur.close()
        _release_conn(conn); conn = None
        if not row:
            return False, None
        return True, (row["ricetta_id"] if isinstance(row, dict) else row[0])
    finally:
        if conn is not None:
            try: conn.rollback(); _release_conn(conn)
            except Exception: pass


@bp.route("/v1/token/verify", methods=["GET", "POST"])
def token_verify():
    """Verifica un token SSO monouso (burn after read). D0 M0.
    Autenticato con MATTER_SERVICE_KEY (Authorization: Bearer), confronto a tempo costante.
    SOLO POST, corpo JSON: {"token": "..."}. Returns: {valid, ricetta_id} — mai l'email.
    GET → 405: il token non si passa nell'indirizzo; se c'è, viene bruciato.
    """
    if request.method == "GET":
        tok_url = (request.args.get("token") or "").strip()
        if tok_url and DATABASE_URL:
            try:
                _brucia_sso(tok_url)        # finito in un URL = compromesso
            except Exception:
                pass
        r = jsonify({"errore": "metodo non ammesso: usa POST con il token nel corpo",
                     "codice": "metodo_non_ammesso"})
        r.status_code = 405
        r.headers["Allow"] = "POST"
        return r

    rifiuto = rifiuto_servizio()
    if rifiuto is not None:
        return rifiuto

    data = request.get_json(silent=True)
    token = data.get("token") if isinstance(data, dict) else None
    if not isinstance(token, str) or not token.strip():
        return jsonify({"valid": False, "errore": "token mancante", "codice": "ingresso_non_valido"}), 400
    if not DATABASE_URL:
        return jsonify({"valid": False, "errore": "database non disponibile"}), 503
    try:
        ok, ricetta_id = _brucia_sso(token.strip())
        if not ok:
            # una sola risposta per sconosciuto, scaduto o già usato
            r = jsonify({"valid": False, "errore": "token non valido, scaduto o già usato",
                         "codice": "token_non_valido"})
        else:
            r = jsonify({"valid": True, "ricetta_id": ricetta_id})
        r.headers["Cache-Control"] = "no-store"
        return r
    except Exception as e:
        return jsonify({"valid": False, "errore": _testo_errore(e)}), 500
