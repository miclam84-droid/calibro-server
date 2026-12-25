"""G1 — proprietà dei menu (specifica approvata dal revisore il 16-17/12).

Un menu appartiene a chi lo crea ('u:<id>' con token valido, 'd:<uuid>' con
X-Device-Id). Solo il proprietario lo legge per modifica, lo salva, ne chiede
pdf ed equilibrio; la lista mostra solo i propri menu; la carta (/carta, /render)
e il QR restano pubblici. I menu orfani (proprietario NULL) non li modifica nessuno.

Il db è una connessione finta in memoria che capisce le poche query della tabella
menu; nessun Postgres, nessuna rete, nessuna AI."""
import json
import re

import flask
import pytest

import routes.menu_builder as mb
import routes.stato as stato

TOKEN = {"tok-utente-a": 101, "tok-utente-b": 202}
DEV_A = "11111111-1111-4111-8111-111111111111"
DEV_B = "22222222-2222-4222-8222-222222222222"

# identità di prova: due utenti con token e due dispositivi anonimi
UTENTE_A = {"X-Token": "tok-utente-a"}
UTENTE_B = {"X-Token": "tok-utente-b"}
DISP_A = {"X-Device-Id": DEV_A}
DISP_B = {"X-Device-Id": DEV_B}
COPPIE = [(UTENTE_A, UTENTE_B), (DISP_A, DISP_B), (UTENTE_A, DISP_B), (DISP_A, UTENTE_B)]


# ───────────────────────── db finto ─────────────────────────
class ColonnaMancante(Exception):
    pgcode = "42703"


class FakeDB:
    def __init__(self, con_colonna=True):
        self.righe = {}          # id -> dict colonne
        self.ordine = 0
        self.con_colonna = con_colonna

    def connessione(self):
        return FakeConn(self)


class FakeConn:
    def __init__(self, db):
        self.db = db

    def cursor(self):
        return FakeCursor(self.db)

    def commit(self):
        pass

    def rollback(self):
        pass


def _valore(riga, espr):
    espr = espr.strip()
    if espr == "1":
        return 1
    m = re.fullmatch(r"jsonb_array_length\((\w+)\)", espr)
    if m:
        return len(riga.get(m.group(1)) or [])
    return riga.get(espr)


class FakeCursor:
    def __init__(self, db):
        self.db = db
        self.risultato = []
        self.rowcount = -1

    def close(self):
        pass

    def execute(self, sql, params=()):
        q = " ".join(sql.split())
        params = list(params or ())
        if re.match(r"(CREATE|ALTER) ", q):
            return
        if q.startswith("SELECT 1 FROM utenti WHERE id = %s") and q.endswith("FOR KEY SHARE"):
            # auth.blocca_account (revisore 19/12 sera): gli account di prova esistono
            self.risultato = [(1,)]
            return
        if "proprietario" in q and not self.db.con_colonna:
            raise ColonnaMancante('column "proprietario" does not exist')
        m = re.fullmatch(r"INSERT INTO menu \((.+?)\) VALUES \((.+)\)", q)
        if m:
            colonne = [x.strip() for x in m.group(1).split(",")]
            riga = dict(zip(colonne, params))
            if isinstance(riga.get("voci"), str):
                riga["voci"] = json.loads(riga["voci"])
            riga.setdefault("proprietario", None)
            self.db.ordine += 1
            riga["_ord"] = self.db.ordine
            self.db.righe[riga["id"]] = riga
            self.rowcount = 1
            return
        m = re.fullmatch(r"SELECT (.+?) FROM menu(?: WHERE (.+?))?(?: ORDER BY .+)?", q)
        if m:
            espr = [x.strip() for x in m.group(1).split(",")]
            righe = self._filtra(m.group(2), params)
            righe.sort(key=lambda r: -r["_ord"])
            self.risultato = [tuple(_valore(r, e) for e in espr) for r in righe]
            return
        m = re.fullmatch(r"UPDATE menu SET (.+?) WHERE (.+)", q)
        if m:
            assegnazioni = [x.strip() for x in m.group(1).split(",")]
            valori = []
            for a in assegnazioni:
                col, dx = [y.strip() for y in a.split("=", 1)]
                if "%s" in dx:
                    v = params.pop(0)
                    if dx.endswith("::jsonb"):
                        v = json.loads(v)
                    valori.append((col, v))
            righe = self._filtra(m.group(2), params)
            for r in righe:
                for col, v in valori:
                    r[col] = v
                self.db.ordine += 1
                r["_ord"] = self.db.ordine
            self.rowcount = len(righe)
            return
        raise AssertionError("query non prevista dal db finto: " + q)

    def _filtra(self, where, params):
        righe = list(self.db.righe.values())
        if not where:
            return righe
        for cond in where.split(" AND "):
            col = cond.split("=")[0].strip()
            v = params.pop(0)
            # come in SQL: NULL = qualunque cosa non è mai vero
            righe = [r for r in righe if r.get(col) is not None and r.get(col) == v]
        return righe

    def fetchone(self):
        return self.risultato[0] if self.risultato else None

    def fetchall(self):
        return list(self.risultato)


# ───────────────────────── app di prova ─────────────────────────
def _crea_app(monkeypatch, db):
    def vietato(*a, **k):
        raise AssertionError("nessuna chiamata di rete o AI nei test G1")

    monkeypatch.setattr(mb, "_conn", db.connessione)
    monkeypatch.setattr(mb, "_release", lambda c: None)
    monkeypatch.setattr(stato, "_utente_da_token", lambda t: TOKEN.get(t))
    import urllib.request
    monkeypatch.setattr(urllib.request, "urlopen", vietato)
    # equilibrio: profilo di gusto finto, nessuna AI
    monkeypatch.setattr(mb, "_stima_profilo_voce", lambda nome, descrizione="": {
        "acido": 3, "dolce": 4, "amaro": 2, "salato": 5, "umami": 4, "texture": "cremosa"})
    # pdf: strada PDFShift finta (nessuna rete)
    monkeypatch.setenv("PDFSHIFT_API_KEY", "finta")
    monkeypatch.setattr(mb, "_pdf_via_pdfshift", lambda source, timeout=35: b"%PDF-finto")
    app = flask.Flask(__name__)
    app.register_blueprint(mb.bp_menu)
    return app.test_client()


@pytest.fixture
def db():
    return FakeDB()


@pytest.fixture
def client(monkeypatch, db):
    return _crea_app(monkeypatch, db)


VOCI = [{"nome": "Spaghetti alle vongole", "prezzo": "14"},
        {"nome": "Tiramisù", "prezzo": "7"}]


def _crea(client, headers, titolo="Carta di prova"):
    r = client.post("/v1/menu/crea", json={"titolo": titolo, "voci": VOCI}, headers=headers)
    assert r.status_code == 200, r.get_json()
    return r.get_json()["id"]


def _orfano(db):
    db.righe["menu-orfano0001"] = {"id": "menu-orfano0001", "titolo": "Vecchia carta", "locale": "",
                                   "lingua": "it", "voci": VOCI, "note": None, "tipo_menu": "food",
                                   "filosofia": "", "tema_grafico": "gastro-bistrot",
                                   "proprietario": None, "_ord": 0}
    return "menu-orfano0001"


# ───────────────────────── test ─────────────────────────
def test_crea_registra_il_proprietario(client, db):
    mid_u = _crea(client, UTENTE_A)
    mid_d = _crea(client, DISP_A)
    assert db.righe[mid_u]["proprietario"] == "u:101"
    assert db.righe[mid_d]["proprietario"] == "d:" + DEV_A


def test_token_valido_prevale_sul_dispositivo(client, db):
    mid = _crea(client, {**UTENTE_A, **DISP_B})
    assert db.righe[mid]["proprietario"] == "u:101"


# ── correzioni chieste dal revisore il 17/12 ──
SCADUTO = {"X-Token": "tok-scaduto"}      # token presente ma non valido / scaduto
SESSIONE_SCADUTA = {"errore": "sessione scaduta: rifai l'accesso", "codice": "sessione_scaduta"}


def test_token_valido_vale_l_utente_anche_con_dispositivo(client, db):
    mid = _crea(client, {**UTENTE_A, **DISP_A})
    assert db.righe[mid]["proprietario"] == "u:101"
    # lo stesso utente lo ritrova da un altro dispositivo, purché col suo token
    assert client.get(f"/v1/menu/{mid}", headers={**UTENTE_A, **DISP_B}).status_code == 200
    r = client.get(f"/v1/menu/{mid}/pdf?template=essenziale", headers=UTENTE_A)
    assert r.status_code == 200 and r.data.startswith(b"%PDF")
    # il dispositivo da solo (senza token) non è l'utente
    assert client.get(f"/v1/menu/{mid}", headers=DISP_A).status_code == 404


@pytest.mark.parametrize("extra", [{}, DISP_A])
def test_token_scaduto_401_su_tutte_le_rotte_menu(client, db, extra):
    """Token presente ma non valido: 401 'sessione scaduta', MAI il ripiego sul dispositivo
    (neppure se X-Device-Id è valido ed è proprio il proprietario)."""
    import io
    mid = _crea(client, DISP_A)
    h = {**SCADUTO, **extra}
    chiamate = [
        client.post("/v1/menu/crea", json={"titolo": "x", "voci": VOCI}, headers=h),
        client.get(f"/v1/menu/{mid}", headers=h),
        client.post(f"/v1/menu/{mid}/salva", json={"titolo": "cambiato"}, headers=h),
        client.get(f"/v1/menu/{mid}/pdf?template=essenziale", headers=h),
        client.get(f"/v1/menu/{mid}/equilibrio", headers=h),
        client.get("/v1/menu/lista", headers=h),
        client.post("/v1/menu/upload-logo", data={"file": (io.BytesIO(b"png"), "logo.png")},
                    content_type="multipart/form-data", headers=h),
    ]
    for r in chiamate:
        assert r.status_code == 401, (r.request.path, r.status_code)
        assert r.get_json() == SESSIONE_SCADUTA, r.request.path
    assert list(db.righe) == [mid]                      # nessun menu nuovo
    assert db.righe[mid]["titolo"] == "Carta di prova"  # nessuna modifica


def test_token_scaduto_nel_corpo_json_401(client, db):
    """Il token può arrivare anche nel corpo JSON (come in _chiave_utente): stessa regola."""
    r = client.post("/v1/menu/crea", json={"titolo": "x", "voci": VOCI, "token": "tok-scaduto"},
                    headers=DISP_A)
    assert r.status_code == 401
    assert r.get_json()["codice"] == "sessione_scaduta"
    assert db.righe == {}


def test_token_scaduto_pdf_401(client):
    mid = _crea(client, DISP_A)
    r = client.get(f"/v1/menu/{mid}/pdf?template=essenziale", headers={**SCADUTO, **DISP_A})
    assert r.status_code == 401
    assert r.get_json()["codice"] == "sessione_scaduta"


UUID_MALFORMATI = [
    "x" * 36,                                    # 36 caratteri, non esadecimali
    "-" * 36,                                    # solo trattini
    "1111111-11111-4111-8111-111111111111",      # trattini nei posti sbagliati (7-5-4-4-12)
    "111111111111111111111111111111111---",      # 36 caratteri, trattini in fondo
    "11111111-1111-4111-8111-11111111111-",      # trattino al posto dell'ultima cifra
    "g1111111-1111-4111-8111-111111111111",      # forma giusta, carattere non esadecimale
    "11111111111141118111111111111111",          # UUID senza trattini: non canonico
    "{11111111-1111-4111-8111-111111111111}",    # con graffe: non canonico
    "anon",
    DEV_A + "'; drop",
]


@pytest.mark.parametrize("dev", UUID_MALFORMATI)
def test_uuid_malformato_nessuna_identita(client, db, dev):
    r = client.post("/v1/menu/crea", json={"titolo": "x", "voci": VOCI}, headers={"X-Device-Id": dev})
    assert r.status_code == 401
    assert r.get_json().get("codice") != "sessione_scaduta"
    assert db.righe == {}
    assert client.get("/v1/menu/lista", headers={"X-Device-Id": dev}).get_json() == {"menu": [], "totale": 0}


def test_uuid_maiuscolo_normalizzato(client, db):
    dev = "aaaaaaaa-bbbb-4ccc-8ddd-eeeeeeeeeeee"
    mid = _crea(client, {"X-Device-Id": dev.upper()})
    assert db.righe[mid]["proprietario"] == "d:" + dev
    assert client.get(f"/v1/menu/{mid}", headers={"X-Device-Id": dev}).status_code == 200
    assert client.get(f"/v1/menu/{mid}", headers={"X-Device-Id": "  " + dev.upper() + " "}).status_code == 200


def test_cambio_dispositivo_404(client, db):
    """Stesso menu, altro UUID (es. browser cancellato o altro telefono): non è più suo."""
    mid = _crea(client, DISP_A)
    for metodo, url in (("get", f"/v1/menu/{mid}"), ("post", f"/v1/menu/{mid}/salva"),
                        ("get", f"/v1/menu/{mid}/pdf?template=essenziale"),
                        ("get", f"/v1/menu/{mid}/equilibrio")):
        r = getattr(client, metodo)(url, headers=DISP_B, **({"json": {"titolo": "mio"}} if metodo == "post" else {}))
        assert r.status_code == 404, url
    assert client.get("/v1/menu/lista", headers=DISP_B).get_json()["menu"] == []
    assert db.righe[mid]["titolo"] == "Carta di prova"
    # la carta pubblica resta raggiungibile da chiunque
    assert client.get(f"/carta/{mid}", headers=DISP_B).status_code == 200


@pytest.mark.parametrize("headers", [{}, {"X-Device-Id": "anon"}, {"X-Device-Id": "x" * 36},
                                     {"X-Device-Id": DEV_A + "'; drop"}])
def test_senza_identita_non_si_crea(client, db, headers):
    r = client.post("/v1/menu/crea", json={"titolo": "x", "voci": VOCI}, headers=headers)
    assert r.status_code == 401
    assert db.righe == {}


@pytest.mark.parametrize("a,b", COPPIE)
def test_b_non_legge_per_modifica(client, a, b):
    mid = _crea(client, a)
    assert client.get(f"/v1/menu/{mid}", headers=a).status_code == 200
    r = client.get(f"/v1/menu/{mid}", headers=b)
    assert r.status_code == 404
    assert "Carta di prova" not in r.get_data(as_text=True)
    assert client.get(f"/v1/menu/{mid}").status_code == 404


@pytest.mark.parametrize("a,b", COPPIE)
def test_b_non_salva(client, db, a, b):
    mid = _crea(client, a)
    r = client.post(f"/v1/menu/{mid}/salva", json={"titolo": "rubato"}, headers=b)
    assert r.status_code == 404
    assert client.post(f"/v1/menu/{mid}/salva", json={"titolo": "rubato"}).status_code == 404
    assert db.righe[mid]["titolo"] == "Carta di prova"
    r = client.post(f"/v1/menu/{mid}/salva", json={"titolo": "Nuovo titolo"}, headers=a)
    assert r.status_code == 200
    assert db.righe[mid]["titolo"] == "Nuovo titolo"


@pytest.mark.parametrize("a,b", COPPIE)
def test_lista_solo_dei_propri(client, db, a, b):
    mid_a = _crea(client, a, "Carta di A")
    mid_b = _crea(client, b, "Carta di B")
    _orfano(db)
    ids_a = [m["id"] for m in client.get("/v1/menu/lista", headers=a).get_json()["menu"]]
    ids_b = [m["id"] for m in client.get("/v1/menu/lista", headers=b).get_json()["menu"]]
    assert ids_a == [mid_a]
    assert ids_b == [mid_b]


def test_lista_senza_identita_vuota(client, db):
    _crea(client, UTENTE_A)
    _orfano(db)
    d = client.get("/v1/menu/lista").get_json()
    assert d == {"menu": [], "totale": 0}


def test_carta_pubblica_leggibile_da_tutti(client, db):
    mid = _crea(client, UTENTE_A)
    orf = _orfano(db)
    for m, titolo in ((mid, "Carta di prova"), (orf, "Vecchia carta")):
        for h in (UTENTE_A, UTENTE_B, DISP_B, {}):
            for url in (f"/carta/{m}", f"/v1/menu/{m}/render?template=essenziale"):
                r = client.get(url, headers=h)
                assert r.status_code == 200, url
                assert titolo in r.get_data(as_text=True)


def test_qr_pubblico(client):
    mid = _crea(client, DISP_A)
    r = client.get(f"/v1/menu/{mid}/qr")
    assert r.status_code == 200
    assert r.mimetype == "image/png"


def test_orfano_non_modificabile(client, db):
    orf = _orfano(db)
    for h in (UTENTE_A, UTENTE_B, DISP_A, DISP_B, {}):
        assert client.get(f"/v1/menu/{orf}", headers=h).status_code == 404
        assert client.post(f"/v1/menu/{orf}/salva", json={"titolo": "mio"}, headers=h).status_code == 404
        assert client.get(f"/v1/menu/{orf}/pdf?template=essenziale", headers=h).status_code == 404
        assert client.get(f"/v1/menu/{orf}/equilibrio", headers=h).status_code == 404
        # nemmeno chi ha una sessione scaduta: 401, nessuna modifica
    r = client.post(f"/v1/menu/{orf}/salva", json={"titolo": "mio"}, headers={**SCADUTO, **DISP_A})
    assert r.status_code == 401
    # lettura pubblica come previsto
    assert client.get(f"/carta/{orf}").status_code == 200
    assert client.get(f"/v1/menu/{orf}/render?template=essenziale").status_code == 200
    assert db.righe[orf]["titolo"] == "Vecchia carta"
    assert db.righe[orf]["proprietario"] is None


@pytest.mark.parametrize("a,b", COPPIE)
def test_pdf_solo_proprietario(client, a, b):
    mid = _crea(client, a)
    assert client.get(f"/v1/menu/{mid}/pdf?template=essenziale", headers=b).status_code == 404
    assert client.get(f"/v1/menu/{mid}/pdf?template=essenziale").status_code == 404
    r = client.get(f"/v1/menu/{mid}/pdf?template=essenziale", headers=a)
    assert r.status_code == 200
    assert r.data.startswith(b"%PDF")


@pytest.mark.parametrize("a,b", COPPIE)
def test_equilibrio_solo_proprietario(client, a, b):
    mid = _crea(client, a)
    assert client.get(f"/v1/menu/{mid}/equilibrio", headers=b).status_code == 404
    assert client.get(f"/v1/menu/{mid}/equilibrio").status_code == 404
    r = client.get(f"/v1/menu/{mid}/equilibrio", headers=a)
    assert r.status_code == 200
    assert r.get_json()["voci_analizzate"] == 2


def test_menu_inesistente_e_altrui_stessa_risposta(client):
    mid = _crea(client, UTENTE_A)
    r_altrui = client.get(f"/v1/menu/{mid}", headers=UTENTE_B)
    r_inesistente = client.get("/v1/menu/menu-nonesiste00", headers=UTENTE_B)
    assert r_altrui.status_code == r_inesistente.status_code == 404
    assert r_altrui.get_json() == r_inesistente.get_json()


def test_upload_logo_richiede_identita(client, monkeypatch):
    import io
    r = client.post("/v1/menu/upload-logo", data={"file": (io.BytesIO(b"png"), "logo.png")},
                    content_type="multipart/form-data")
    assert r.status_code == 401
    import pixabay_riempi
    monkeypatch.setattr(pixabay_riempi, "_carica_cloudinary", lambda b, pid: "https://esempio.invalid/logo.png")
    r = client.post("/v1/menu/upload-logo", data={"file": (io.BytesIO(b"png"), "logo.png")},
                    content_type="multipart/form-data", headers=DISP_A)
    assert r.status_code == 200
    assert r.get_json()["url"] == "https://esempio.invalid/logo.png"


def test_colonna_mancante_risponde_503(monkeypatch):
    db = FakeDB(con_colonna=False)
    client = _crea_app(monkeypatch, db)
    db.righe["menu-vecchio0001"] = {"id": "menu-vecchio0001", "titolo": "Vecchia", "locale": "",
                                    "lingua": "it", "voci": VOCI, "note": None, "_ord": 0}
    r = client.post("/v1/menu/crea", json={"titolo": "x", "voci": VOCI}, headers=DISP_A)
    assert r.status_code == 503
    assert "sql/G1_menu_proprietario.sql" in r.get_json()["errore"]
    for metodo, url in (("get", "/v1/menu/menu-vecchio0001"), ("post", "/v1/menu/menu-vecchio0001/salva"),
                        ("get", "/v1/menu/menu-vecchio0001/pdf"), ("get", "/v1/menu/menu-vecchio0001/equilibrio"),
                        ("get", "/v1/menu/lista")):
        r = getattr(client, metodo)(url, headers=DISP_A, **({"json": {}} if metodo == "post" else {}))
        assert r.status_code == 503, url
    # la carta pubblica non dipende dalla colonna
    assert client.get("/carta/menu-vecchio0001?template=essenziale").status_code == 200


def test_il_codice_non_crea_la_colonna():
    """La colonna proprietario la aggiunge solo sql/G1_menu_proprietario.sql."""
    import inspect
    sorgente = inspect.getsource(mb)
    assert not re.search(r"ADD COLUMN[^\n]*proprietario", sorgente)


# ── file SQL: nessuna assegnazione di proprietari ai menu esistenti ──
def _sql_g1_senza_commenti():
    import pathlib
    testo = (pathlib.Path(__file__).resolve().parent.parent / "sql" / "G1_menu_proprietario.sql").read_text()
    return re.sub(r"--[^\n]*", "", testo)


def test_sql_g1_non_assegna_proprietari():
    """Il comando SQL aggiunge solo la colonna nullable: niente UPDATE, niente DEFAULT,
    niente SET NOT NULL / NOT NULL, niente INSERT/DELETE. I menu esistenti restano orfani."""
    sql = _sql_g1_senza_commenti().upper()
    for vietato in (r"\bUPDATE\b", r"\bDEFAULT\b", r"\bNOT\s+NULL\b", r"\bSET\b",
                    r"\bINSERT\b", r"\bDELETE\b", r"\bTRUNCATE\b", r"\bDROP\b"):
        assert not re.search(vietato, sql), vietato
    assert re.search(r"ALTER TABLE MENU ADD COLUMN IF NOT EXISTS PROPRIETARIO TEXT\s*;", sql)
    # una sola modifica di schema
    assert len(re.findall(r"\bALTER\s+TABLE\b", sql)) == 1


def test_sql_g1_impronta_invariata():
    sql = _sql_g1_senza_commenti()
    assert "n_nodi <> 7418 OR n_prodotti <> 1647" in sql


# ── frontend: il 401 'sessione_scaduta' è gestito dove si chiamano crea/salva/pdf ──
@pytest.mark.parametrize("percorso", ["static/menu-nuovo.js", "static/matter.js", "templates/chat-nuovo.html"])
def test_frontend_gestisce_sessione_scaduta(percorso):
    import pathlib
    testo = (pathlib.Path(__file__).resolve().parent.parent / percorso).read_text()
    assert "sessione_scaduta" in testo, percorso
