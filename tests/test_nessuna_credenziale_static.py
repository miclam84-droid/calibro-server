"""Sicurezza 19/12: nessun file servito al pubblico deve contenere credenziali precompilate.
static/quality_test.html conteneva email e password di un account nei campi del modulo."""
import pathlib, re

RADICE = pathlib.Path(__file__).resolve().parent.parent


def _servibili():
    for cart in ("static", "templates"):
        for f in (RADICE / cart).rglob("*.html"):
            yield f


def test_nessun_campo_password_precompilato():
    trovati = []
    for f in _servibili():
        t = f.read_text(encoding="utf-8", errors="ignore")
        for m in re.finditer(r'<input[^>]*type="password"[^>]*>', t, re.I):
            if re.search(r'value="[^"]+"', m.group(0)):
                trovati.append(f.name)
    assert not trovati, f"password precompilate in: {trovati}"


def test_quality_test_senza_email_precompilata():
    # PR #791 (revisore 19/12 notte) toglie del tutto la pagina: se il file non c'è, va bene così.
    f = RADICE / "static" / "quality_test.html"
    if not f.exists():
        return
    t = f.read_text(encoding="utf-8")
    assert not re.search(r'id="email" value="[^"]+@', t)
