# Configurazione di gunicorn, caricata automaticamente dalla cartella del progetto.
# Unico scopo (revisore 12/12/2026): se il log di accesso viene acceso, una credenziale passata per
# errore nell'indirizzo (?s=, ?secret=, ?token=, ?key=, ?admin_secret=) NON deve finire nei log.
# Il valore viene sostituito con [OSCURATO] in ogni campo del log che contiene l'indirizzo.
# Non cambia il comportamento dell'app: tocca solo il testo scritto nei log di gunicorn.
import re

from gunicorn.glogging import Logger

_SENSIBILI = re.compile(r"(?i)((?:^|[?&])(?:s|secret|token|key|admin_secret)=)[^&\s\"]*")


def oscura(testo):
    if not isinstance(testo, str) or "=" not in testo:
        return testo
    return _SENSIBILI.sub(r"\1[OSCURATO]", testo)


class LoggerOscurato(Logger):
    def atoms(self, resp, req, environ, request_time):
        a = super().atoms(resp, req, environ, request_time)
        for k in ("r", "q", "U", "f"):   # riga della richiesta, query, percorso, referer
            if k in a:
                a[k] = oscura(a[k])
        return a


logger_class = LoggerOscurato


# ── Worker e tempi (PR config-gunicorn, dopo la verifica fallita della #759, 14/12/2026) ──
# Railway avvia il servizio con il comando del pannello "gunicorn app:app", senza opzioni:
# il Procfile non viene usato. Gunicorn però legge SEMPRE questo file dalla cartella del progetto,
# quindi la configurazione vive qui, nel repository, con storia e revisione.
# Attenzione: un'opzione scritta nel comando di avvio prevale su questo file. Il comando deve
# restare "gunicorn app:app" senza --workers, --threads, --worker-class o --timeout.
workers = 2                 # processi
worker_class = "gthread"    # worker a thread: una chat in streaming non blocca il resto del sito
threads = 8                 # thread per processo: 16 richieste contemporanee (prova di carico, PR #759)
timeout = 120               # con gthread controlla che il processo sia vivo, non la durata della chat
graceful_timeout = 30
