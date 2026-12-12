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
