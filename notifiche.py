# ============================================================
# notifiche.py — invio email via Resend. Util autocontenuto (os + urllib).
# Usato da app.py (registrazione/reset) e dal blueprint admin (assistenza).
# ============================================================
import os


def _invia_email_resend(to, subject, body_html, body_text=None):
    """Invia email via Resend. Mittente: onboarding@resend.dev (sandbox) finché
    non viene verificato un dominio proprio — allora cambiare RESEND_FROM.
    Ritorna True se ok, False se fallisce (mai blocca il flusso chiamante).
    Per sapere PERCHÉ è fallita usare _invia_email_resend_esito."""
    return _invia_email_resend_esito(to, subject, body_html, body_text)["esito"] == "inviata"


def _solo_sigla(valore, massimo=40):
    """Tiene solo lettere/cifre/_.- (niente spazi, @, testo libero): così nel log
    non può finire un'email o un messaggio del provider."""
    import re
    return re.sub(r"[^A-Za-z0-9_.-]", "", str(valore or ""))[:massimo]


def _invia_email_resend_esito(to, subject, body_html, body_text=None):
    """Come _invia_email_resend ma dice com'è andata, senza dati personali.
    Ritorna un dict con:
      esito: inviata | rifiutata (4xx) | errore_provider (5xx o risposta inattesa) |
             errore_rete | non_chiamato (chiave mancante) | errore
      provider: 'resend'; codice: stato HTTP se c'è; categoria: tipo d'errore;
      errore_provider: il campo 'name' della risposta Resend (es. validation_error).
    Mai email, oggetto, corpo, link o testo libero del provider. Non solleva mai."""
    esito = {"provider": "resend"}
    api_key = os.environ.get("RESEND_API_KEY", "")
    if not api_key:
        esito.update(esito="non_chiamato", categoria="chiave_mancante")
        return esito
    mittente = os.environ.get("RESEND_FROM", "onboarding@resend.dev")
    try:
        import urllib.request, urllib.error, json as _json
        payload = _json.dumps({
            "from": f"Matter <{mittente}>",
            "to": [to],
            "subject": subject,
            "html": body_html,
            "text": body_text or body_html
        }).encode()
        req = urllib.request.Request(
            "https://api.resend.com/emails",
            data=payload,
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json"
            },
            method="POST"
        )
        try:
            with urllib.request.urlopen(req, timeout=10) as r:
                esito["codice"] = r.status
                if r.status == 200:
                    esito["esito"] = "inviata"
                else:
                    esito.update(esito="errore_provider", categoria="risposta_inattesa")
                return esito
        except urllib.error.HTTPError as e:
            esito["codice"] = e.code
            esito["esito"] = "rifiutata" if 400 <= e.code < 500 else "errore_provider"
            esito["categoria"] = f"http_{str(e.code)[:1]}xx"
            try:
                nome = (_json.loads(e.read().decode("utf-8", "replace") or "{}") or {}).get("name")
                if nome:
                    esito["errore_provider"] = _solo_sigla(nome)
            except Exception:
                pass
            return esito
        except (urllib.error.URLError, TimeoutError, OSError) as e:
            esito.update(esito="errore_rete", categoria=_solo_sigla(type(e).__name__))
            return esito
    except Exception as e:
        esito.update(esito="errore", categoria=_solo_sigla(type(e).__name__))
        return esito
