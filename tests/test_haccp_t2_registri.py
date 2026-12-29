"""HACCP T2 (direzione v2 §6, criteri A4-A10): registri base, rotte Flask VERE su Postgres VERO.

Schema creato dai file di migrazione veri (T1 poi T2). Prove:
  1. matrice ruoli × rotte (operatore registra; titolare/responsabile configurano; verificatore e
     titolare controfirmano; consulente solo lettura) e un rifiuto non scrive niente;
  2. isolamento fra locali (A8): 404 identico a «locale inesistente» su ogni rotta, oggetti (punti,
     registrazioni, non conformità) di un altro locale non si toccano;
  3. 401 (senza sessione, account disattivato), CSRF, stesso sito, solo JSON;
  4. valori: NaN, infinito, stringhe, fuori scala, due decimali → 400 (A7); esito ai bordi della
     soglia; doppio invio = una riga (A7);
  5. registro solo in aggiunta: correzione = riga nuova, originale intatta (A6, R12); fuori limite →
     non conformità aperta; chiusura solo con azione e decisione (A5);
  6. nessuna soglia senza fonte (V1, A4); giorno in Europe/Rome;
  7. PDF e CSV: avvertenza e impronta su ogni pagina, fonte di ogni soglia, impronta uguale al JSON
     (A9), CSV con = + - @ neutralizzati; nessuna parola vietata da V3 (A10);
  8. GET senza scritture; 503 senza tabelle o senza libreria valida.
"""
import json
import re
import zlib

import pytest

import auth
import config
import db as dbmod
import haccp_libreria as LIB
import routes.persone_locale as PL
import routes.registri_haccp as RH
from app import app as APP

from haccp_t2_ambiente import db_t1, db_t2, pg_haccp, sql, svuota  # noqa: F401

N_UTENTI = 8
SESS = {n: "sessione-finta-haccp-t2-%02d-" % n + "s" * 24 for n in range(1, N_UTENTI + 1)}
EMAIL = {n: "persona%02d@example.com" % n for n in range(1, N_UTENTI + 1)}
CHIAVE_FINTA = "chiave-locale-finta-solo-test-haccp-t2-0123456789"
# 1 titolare A, 2 responsabile A, 3 operatore A, 4 verificatore A, 5 consulente A, 6 titolare B,
# 7 nessun locale, 8 operatore A con l'account disattivato
ATTORI = {"titolare": 1, "responsabile": 2, "operatore": 3, "verificatore": 4, "consulente": 5,
          "estraneo": 6, "nessuno": 7}
A, B = 1, 2
_conta = {"n": 0}


@pytest.fixture(scope="module")
def base(pg_haccp):  # noqa: F811
    return db_t2(pg_haccp, "t2rotte")


@pytest.fixture
def amb(base, monkeypatch):
    def chiudi(conn):
        try:
            conn.close()
        except Exception:
            pass
    for mod in (dbmod, auth):
        monkeypatch.setattr(mod, "_get_conn", base)
        monkeypatch.setattr(mod, "_release_conn", chiudi)
    monkeypatch.setattr(config, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setattr(auth, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setenv(PL.VAR_CHIAVE, CHIAVE_FINTA)
    monkeypatch.delenv(PL.VAR_CHIAVE_PRECEDENTE, raising=False)
    prepara(base)
    return base


def prepara(nuova):
    svuota(nuova)
    h = auth._hash_pw("password-finta-123")
    for n in range(1, N_UTENTI + 1):
        sql(nuova, "INSERT INTO utenti (email, password_h, attivo) VALUES (%s, %s, %s)", (EMAIL[n], h, n != 8))
        sql(nuova, "INSERT INTO sessioni (token, user_id) VALUES (%s, %s)", (SESS[n], n))
    sql(nuova, "INSERT INTO locale (nome, tipo_attivita, creato_da) VALUES ('Forno A', 'panificio_pasticceria', 1), "
               "('Bar B', 'bar', 6)")
    for lid, uid, ruolo in [(A, 1, "titolare_osa"), (A, 2, "responsabile_haccp"), (A, 3, "operatore"),
                            (A, 4, "verificatore"), (A, 5, "consulente_lettura"), (A, 8, "operatore"),
                            (B, 6, "titolare_osa")]:
        sql(nuova, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (%s, %s, %s)", (lid, uid, ruolo))
    s03 = LIB.soglia_da_voce("frigo", "CF-03", tipo_attivita="panificio_pasticceria")
    s05 = LIB.soglia_da_voce("freezer", "CF-05", tipo_attivita="panificio_pasticceria")
    s03b = LIB.soglia_da_voce("frigo", "CF-03", tipo_attivita="bar")
    mot = "valore di prova dei test, da convalidare"
    punti = [  # id 1..8: (locale, tipo, nome, frequenza, origine, min, max, tempo, voce, fonte, motivazione, misura, contesto)
        (A, "frigo", "Frigo vetrina", "ogni_giorno", "libreria", None, 4.0, None, "CF-03", s03["fonte"], None,
         "prodotto", s03["contesto"]),
        (A, "freezer", "Freezer", "ogni_giorno", "libreria", None, -18.0, None, "CF-05", s05["fonte"], None,
         "prodotto", s05["contesto"]),
        (A, "banco_caldo", "Banco caldo", "ogni_giorno", "scelta_osa", 65.0, None, None, None, None, mot, "prodotto", None),
        (A, "abbattitore", "Abbattitore", "al_bisogno", "scelta_osa", None, 10.0, 90, None, None, mot, "cuore", None),
        (A, "friggitrice", "Friggitrice", "ogni_giorno", "scelta_osa", None, 20.0, None, None, None, mot, "bagno", None),
        (A, "sanificazione", "Piani di lavoro", "ogni_giorno", "non_applicabile", None, None, None, None, None, None,
         None, None),
        (A, "ricevimento_merci", "Merci refrigerate", "al_bisogno", "da_stabilire", None, None, None, None, None, None,
         None, None),
        (B, "frigo", "Frigo B", "ogni_giorno", "libreria", None, 4.0, None, "CF-03", s03b["fonte"], None,
         "prodotto", s03b["contesto"]),
    ]
    for lid, tipo, nome, freq, orig, smin, smax, tmax, voce, fonte, mot, misura, ctx in punti:
        creato = 1 if lid == A else 7   # membro 1 = titolare A, membro 7 = titolare B
        con_soglia = orig in ("libreria", "scelta_osa")
        sql(nuova, "INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, soglia_min, soglia_max, "
                   "tempo_max_min, libreria_voce, fonte_testo, motivazione_osa, misura, contesto_testo, soglia_da, "
                   "soglia_il, creato_da) VALUES (%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s)",
            (lid, tipo, nome, freq, orig, smin, smax, tmax, voce, fonte, mot, misura, ctx,
             creato if con_soglia else None, "2026-12-01T10:00:00Z" if con_soglia else None, creato))


FRIGO, FREEZER, CALDO, ABBATTITORE, FRIGGITRICE, SANIF, MERCI, FRIGO_B = range(1, 9)


def chiave():
    _conta["n"] += 1
    return "chiave-test-%012d" % _conta["n"]


def _cl():
    return APP.test_client()


def _get(url, n):
    return _cl().get(url, headers={"Authorization": "Bearer " + SESS[n]} if n else {})


def _post(url, n, corpo=None, csrf=None, headers=None):
    h = {"Authorization": "Bearer " + SESS[n]} if n else {}
    if n:
        h["X-CSRF-Token"] = PL.csrf_per(n, SESS[n]) if csrf is None else csrf
    h.update(headers or {})
    return _cl().post(url, json={} if corpo is None else corpo, headers=h)


def reg(n, punto, lid=A, **campi):
    corpo = {"punto_id": punto, "chiave": campi.pop("chiave", None) or chiave()}
    corpo.update(campi)
    return _post("/v1/locali/%d/haccp/registrazioni" % lid, n, corpo)


def _impronta_dati(nuova):
    out = []
    for t in ("haccp_punto", "haccp_registrazione", "haccp_nc", "haccp_nc_chiusura", "haccp_controfirma",
              "haccp_nc_verifica"):
        out.append(sql(nuova, "SELECT md5(coalesce(string_agg(x::text, ',' ORDER BY x.id), '')) FROM %s x" % t)[0][0])
    return tuple(out)


def _oggi(nuova):
    return sql(nuova, "SELECT (now() AT TIME ZONE 'Europe/Rome')::date")[0][0].isoformat()


# ═══════════════════ 1. matrice ruoli × rotte ═══════════════════

def _rotte(lid, nuova):
    oggi = _oggi(nuova)
    return {
        "oggi": ("GET", "/v1/locali/%d/haccp/oggi" % lid, None),
        "libreria": ("GET", "/v1/locali/%d/haccp/libreria" % lid, None),
        "registro": ("GET", "/v1/locali/%d/haccp/registro?dal=%s&al=%s" % (lid, oggi, oggi), None),
        "pdf": ("GET", "/v1/locali/%d/haccp/export.pdf?dal=%s&al=%s" % (lid, oggi, oggi), None),
        "csv": ("GET", "/v1/locali/%d/haccp/export.csv?dal=%s&al=%s" % (lid, oggi, oggi), None),
        "crea_punto": ("POST", "/v1/locali/%d/haccp/punti" % lid,
                       {"tipo": "frigo", "nome": "Frigo nuovo", "soglia": {"origine": "libreria", "voce": "CF-03"}}),
        "soglia": ("POST", "/v1/locali/%d/haccp/punti/%d/soglia" % (lid, FRIGO if lid == A else FRIGO_B),
                   {"soglia": {"origine": "scelta_osa", "max": 3.0, "misura": "prodotto",
                               "motivazione": "più prudente, da convalidare"}}),
        "disattiva": ("POST", "/v1/locali/%d/haccp/punti/%d/disattiva" % (lid, FRIGO if lid == A else FRIGO_B), {}),
        "registra": ("POST", "/v1/locali/%d/haccp/registrazioni" % lid,
                     {"punto_id": FRIGO if lid == A else FRIGO_B, "valore": 3.0, "chiave": None}),
        "sanificazioni": ("POST", "/v1/locali/%d/haccp/sanificazioni-fatte" % lid, {"chiave": None}),
        "chiudi_nc": ("POST", "/v1/locali/%d/haccp/nc/%s/chiudi" % (lid, "{nc}"),
                      {"azione_correttiva": "spostato il prodotto in un altro frigo", "decisione_prodotto": "bloccato",
                       "quantita": "2 vaschette"}),
        "controfirma": ("POST", "/v1/locali/%d/haccp/controfirma" % lid, {"giorno": oggi, "impronta": "{imp}"}),
        "verifica_nc": ("POST", "/v1/locali/%d/haccp/nc/%s/verifica" % (lid, "{ncv}"), {"nota": "controllato"}),
    }


ATTESI = {  # rotta → ruoli ammessi
    "oggi": set(ATTORI) - {"estraneo", "nessuno"}, "libreria": set(ATTORI) - {"estraneo", "nessuno"},
    "registro": set(ATTORI) - {"estraneo", "nessuno"}, "pdf": set(ATTORI) - {"estraneo", "nessuno"},
    "csv": set(ATTORI) - {"estraneo", "nessuno"},
    "crea_punto": {"titolare", "responsabile"}, "soglia": {"titolare", "responsabile"},
    "disattiva": {"titolare", "responsabile"},
    "registra": {"titolare", "responsabile", "operatore"}, "sanificazioni": {"titolare", "responsabile", "operatore"},
    "chiudi_nc": {"titolare", "responsabile", "operatore"}, "controfirma": {"titolare", "verificatore"},
    "verifica_nc": {"titolare", "verificatore"},
}


def _prepara_nc_e_impronta(nuova):
    r = reg(3, FRIGO, valore=9.0)
    assert r.status_code == 201, r.get_json()
    nc = r.get_json()["nc"]["id"]
    # una seconda non conformità chiusa dall'operatore: da verificare (verificatore o titolare)
    ncv = reg(3, FRIGO, valore=9.5).get_json()["nc"]["id"]
    assert _post("/v1/locali/%d/haccp/nc/%d/chiudi" % (A, ncv), 3,
                 {"azione_correttiva": "spostato in altro frigo", "decisione_prodotto": "nessun_prodotto"}).status_code == 200
    _prepara_nc_e_impronta.ncv = ncv
    imp = _get("/v1/locali/%d/haccp/oggi" % A, 1).get_json()["impronta_giorno"]
    return nc, imp


def _chiama(metodo, url, corpo, n, nc, imp):
    url = url.replace("{nc}", str(nc)).replace("{ncv}", str(getattr(_prepara_nc_e_impronta, "ncv", 0)))
    if corpo is not None:
        corpo = json.loads(json.dumps(corpo).replace("{imp}", imp))
        if "chiave" in corpo:
            corpo["chiave"] = chiave()
    return _get(url, n) if metodo == "GET" else _post(url, n, corpo)


@pytest.mark.parametrize("rotta", sorted(ATTESI))
@pytest.mark.parametrize("attore", sorted(ATTORI))
def test_matrice_ruoli_per_rotta(amb, rotta, attore):
    nc, imp = _prepara_nc_e_impronta(amb)
    metodo, url, corpo = _rotte(A, amb)[rotta]
    prima = _impronta_dati(amb)
    r = _chiama(metodo, url, corpo, ATTORI[attore], nc, imp)
    if attore in ATTESI[rotta]:
        assert r.status_code in (200, 201), (rotta, attore, r.status_code, r.get_data()[:300])
    else:
        atteso = 404 if attore in ("estraneo", "nessuno") else 403
        assert r.status_code == atteso, (rotta, attore, r.status_code)
        assert r.get_json()["codice"] == ("non_trovato" if atteso == 404 else "ruolo_insufficiente")
        assert _impronta_dati(amb) == prima                        # un rifiuto non scrive niente


def test_matrice_dichiarata_uguale_a_quella_dei_trigger(amb):
    """Seconda difesa: i trigger in DB usano gli stessi insiemi di ruoli delle rotte (TEST-9)."""
    corpo = sql(amb, "SELECT pg_get_functiondef('haccp_registrazione_controlla'::regproc)")[0][0]
    assert set(re.findall(r"'(titolare_osa|responsabile_haccp|operatore|verificatore|consulente_lettura)'", corpo)) \
        == set(RH.PUO_REGISTRARE)
    corpo = sql(amb, "SELECT pg_get_functiondef('haccp_membro_controlla'::regproc)")[0][0]
    chiusura = re.search(r"'haccp_nc_chiusura' THEN ARRAY\[([^\]]*)\]", corpo).group(1)
    firma = re.search(r"'haccp_controfirma' THEN ARRAY\[([^\]]*)\]", corpo).group(1)
    assert set(re.findall(r"'(\w+)'", chiusura)) == set(RH.PUO_CHIUDERE_NC)
    assert set(re.findall(r"'(\w+)'", firma)) == set(RH.PUO_CONTROFIRMARE)
    verifica = re.search(r"'haccp_nc_verifica' THEN ARRAY\[([^\]]*)\]", corpo).group(1)
    rilascio = re.search(r"'rilasciato_dopo_valutazione' THEN\s+ammessi := ARRAY\[([^\]]*)\]", corpo).group(1)
    assert set(re.findall(r"'(\w+)'", verifica)) == set(RH.PUO_VERIFICARE_NC)
    assert set(re.findall(r"'(\w+)'", rilascio)) == set(RH.PUO_RILASCIARE)


def test_account_disattivato_401_e_senza_sessione_401(amb):
    assert reg(8, FRIGO, valore=3.0).status_code == 401
    assert _get("/v1/locali/1/haccp/oggi", 8).status_code == 401
    assert _get("/v1/locali/1/haccp/oggi", None).status_code == 401
    r = _cl().post("/v1/locali/1/haccp/registrazioni", json={"punto_id": FRIGO, "valore": 3.0, "chiave": chiave()})
    assert r.status_code == 401
    assert sql(amb, "SELECT count(*) FROM haccp_registrazione")[0][0] == 0


def test_csrf_stesso_sito_e_json(amb):
    corpo = {"punto_id": FRIGO, "valore": 3.0, "chiave": chiave()}
    assert _post("/v1/locali/1/haccp/registrazioni", 3, corpo, csrf="0" * 64).status_code == 403
    assert _post("/v1/locali/1/haccp/registrazioni", 3, corpo, csrf=PL.csrf_per(1, SESS[1])).status_code == 403
    assert _post("/v1/locali/1/haccp/registrazioni", 3, corpo,
                 headers={"Origin": "https://altro.example"}).status_code == 403
    r = _cl().post("/v1/locali/1/haccp/registrazioni", data="punto_id=1",
                   headers={"Authorization": "Bearer " + SESS[3], "X-CSRF-Token": PL.csrf_per(3, SESS[3]),
                            "Content-Type": "application/x-www-form-urlencoded"})
    assert r.status_code == 403
    assert sql(amb, "SELECT count(*) FROM haccp_registrazione")[0][0] == 0


# ═══════════════════ 2. isolamento fra locali (A8) ═══════════════════

@pytest.mark.parametrize("rotta", sorted(ATTESI))
def test_isolamento_404_identico_a_locale_inesistente(amb, rotta):
    """Il titolare di B su ogni rotta di A riceve lo stesso 404 di un locale che non esiste."""
    nc, imp = _prepara_nc_e_impronta(amb)
    prima = _impronta_dati(amb)
    metodo, url, corpo = _rotte(A, amb)[rotta]
    r1 = _chiama(metodo, url, corpo, 6, nc, imp)
    metodo, url, corpo = _rotte(999, amb)[rotta]
    r2 = _chiama(metodo, url, corpo, 6, nc, imp)
    assert r1.status_code == r2.status_code == 404
    assert r1.get_json() == r2.get_json()
    assert _impronta_dati(amb) == prima


def test_oggetti_di_un_altro_locale_non_si_toccano(amb):
    """Il titolare di B, nel SUO locale, prova a usare punti, registrazioni e non conformità di A."""
    nc, _imp = _prepara_nc_e_impronta(amb)
    rid = sql(amb, "SELECT id FROM haccp_registrazione")[0][0]
    prima = _impronta_dati(amb)
    assert reg(6, FRIGO, lid=B, valore=3.0).status_code == 404                     # punto di A
    assert _post("/v1/locali/2/haccp/punti/%d/soglia" % FRIGO, 6,
                 {"soglia": {"origine": "da_stabilire"}}).status_code == 404
    assert _post("/v1/locali/2/haccp/punti/%d/disattiva" % FRIGO, 6, {}).status_code == 404
    assert _post("/v1/locali/2/haccp/nc/%d/chiudi" % nc, 6,
                 {"azione_correttiva": "prova di accesso", "decisione_prodotto": "nessun_prodotto"}).status_code == 404
    assert reg(6, FRIGO_B, lid=B, valore=3.0, corregge_id=rid, motivo_correzione="prova").status_code == 404
    assert _post("/v1/locali/2/haccp/nc/%d/verifica" % _prepara_nc_e_impronta.ncv, 6, {}).status_code == 404
    assert _impronta_dati(amb) == prima
    # e i dati di A non compaiono nel registro di B
    oggi = _oggi(amb)
    j = _get("/v1/locali/2/haccp/registro?dal=%s&al=%s" % (oggi, oggi), 6).get_json()
    assert j["registrazioni"] == [] and j["non_conformita"] == []


# ═══════════════════ 3. valori, esito, idempotenza ═══════════════════

@pytest.mark.parametrize("valore", ["NaN", "Infinity", "-Infinity", "\"3.5\"", "true", "null", "3.55", "4.05",
                                    "151", "-50.1", "1e400", "[3]", "{}"])
def test_valori_non_validi_400(amb, valore):
    corpo = '{"punto_id": %d, "chiave": "%s", "valore": %s}' % (FRIGO, chiave(), valore)
    r = _cl().post("/v1/locali/1/haccp/registrazioni", data=corpo,
                   headers={"Authorization": "Bearer " + SESS[3], "X-CSRF-Token": PL.csrf_per(3, SESS[3]),
                            "Content-Type": "application/json"})
    assert r.status_code == 400, (valore, r.get_json())
    assert sql(amb, "SELECT count(*) FROM haccp_registrazione")[0][0] == 0


@pytest.mark.parametrize("punto,campi,esito", [
    (FRIGO, {"valore": 4.0}, "entro_limite"), (FRIGO, {"valore": 4.1}, "fuori_limite"),
    (FRIGO, {"valore": -2.0}, "entro_limite"), (FRIGO, {"valore": 0}, "entro_limite"),
    (FREEZER, {"valore": -18.0}, "entro_limite"), (FREEZER, {"valore": -17.9}, "fuori_limite"),
    (FREEZER, {"valore": -25}, "entro_limite"),
    (CALDO, {"valore": 65.0}, "entro_limite"), (CALDO, {"valore": 64.9}, "fuori_limite"),
    (ABBATTITORE, {"valore": 10.0, "durata_min": 90, "prodotto": "Crema"}, "entro_limite"),
    (ABBATTITORE, {"valore": 10.1, "durata_min": 90, "prodotto": "Crema"}, "fuori_limite"),
    (ABBATTITORE, {"valore": 3.0, "durata_min": 91, "prodotto": "Crema"}, "fuori_limite"),
    (FRIGGITRICE, {"olio_azione": "controllo", "valore": 20.0}, "entro_limite"),
    (FRIGGITRICE, {"olio_azione": "controllo", "valore": 20.1}, "fuori_limite"),
    (FRIGGITRICE, {"olio_azione": "sostituzione"}, "non_valutabile"),
    (SANIF, {"eseguito": True}, "entro_limite"), (SANIF, {"eseguito": False}, "fuori_limite"),
    (MERCI, {"fornitore": "Latteria", "prodotto": "Panna", "merce_esito": "accettato", "valore": 3.0}, "non_valutabile"),
    (MERCI, {"fornitore": "Latteria", "prodotto": "Panna", "merce_esito": "respinto"}, "non_valutabile"),
])
def test_esito_ai_bordi_e_non_conformita(amb, punto, campi, esito):
    r = reg(3, punto, **campi)
    assert r.status_code == 201, r.get_json()
    j = r.get_json()
    assert j["registrazione"]["esito"] == esito
    apre_nc = esito == "fuori_limite" or campi.get("merce_esito") == "respinto"
    assert (j["nc"] is not None) == apre_nc
    if apre_nc:
        assert j["nc"]["stato"] == "aperta"
    assert sql(amb, "SELECT count(*) FROM haccp_nc")[0][0] == (1 if apre_nc else 0)


def test_soglia_da_stabilire_e_non_valutabile_mai_verde(amb):
    r = _post("/v1/locali/1/haccp/punti", 1, {"tipo": "banco_caldo", "nome": "Vetrina calda"})
    assert r.status_code == 201
    p = r.get_json()["punto"]
    assert p["soglia"]["origine"] == "da_stabilire" and p["soglia"]["testo_da_stabilire"] == LIB.DA_STABILIRE
    assert reg(3, p["id"], valore=70.0).get_json()["registrazione"]["esito"] == "non_valutabile"
    assert reg(3, p["id"], valore=10.0).get_json()["registrazione"]["esito"] == "non_valutabile"


def test_doppio_invio_una_riga(amb):
    k = chiave()
    r1 = reg(3, FRIGO, valore=9.0, chiave=k)
    r2 = reg(3, FRIGO, valore=9.0, chiave=k)
    assert r1.status_code == 201 and r2.status_code == 200 and r2.get_json()["duplicato"] is True
    assert r1.get_json()["registrazione"]["id"] == r2.get_json()["registrazione"]["id"]
    assert r2.get_json()["nc"]["id"] == r1.get_json()["nc"]["id"]
    assert sql(amb, "SELECT count(*) FROM haccp_registrazione")[0][0] == 1
    assert sql(amb, "SELECT count(*) FROM haccp_nc")[0][0] == 1
    # la stessa chiave da un'altra persona o per un altro punto: rifiutata, niente scritto
    assert reg(2, FRIGO, valore=3.0, chiave=k).status_code == 409
    assert reg(3, FREEZER, valore=-20.0, chiave=k).status_code == 409
    assert sql(amb, "SELECT count(*) FROM haccp_registrazione")[0][0] == 1


def test_doppio_invio_concorrente_una_riga(amb):
    """A7 sotto concorrenza (TEST-3, ordine forzato con i lucchetti di Postgres, non con attese a
    tempo): la prima richiesta ha inserito ma non ha ancora confermato; la seconda, con la stessa
    chiave, aspetta sull'indice unico e alla conferma della prima risponde «duplicato», una riga sola."""
    import threading
    import time
    k = chiave()
    prima = amb()
    cur = prima.cursor()
    cur.execute("INSERT INTO haccp_registrazione (locale_id, punto_id, membro_id, tipo, valore, soglia_origine, "
                "soglia_max, libreria_voce, fonte_testo, misura, contesto_testo, esito, chiave) SELECT 1, 1, 3, "
                "'temperatura', 9.0, soglia_origine, soglia_max, libreria_voce, fonte_testo, misura, contesto_testo, "
                "'fuori_limite', %s FROM haccp_punto WHERE id = 1", (k,))
    esito = {}
    t = threading.Thread(target=lambda: esito.setdefault("r", reg(3, FRIGO, valore=9.0, chiave=k)))
    t.start()
    for _ in range(300):                                   # la seconda è in attesa di un lucchetto
        if sql(amb, "SELECT count(*) FROM pg_stat_activity WHERE wait_event_type = 'Lock' "
                    "AND query LIKE 'INSERT INTO haccp_registrazione%%'")[0][0]:
            break
        time.sleep(0.02)
    else:
        prima.rollback()
        pytest.fail("la seconda richiesta non si è messa in attesa")
    prima.commit()
    prima.close()
    t.join(30)
    r = esito["r"]
    assert r.status_code == 200 and r.get_json()["duplicato"] is True, r.get_json()
    assert sql(amb, "SELECT count(*) FROM haccp_registrazione")[0][0] == 1
    assert sql(amb, "SELECT count(*) FROM haccp_nc")[0][0] == 1


def test_campi_estranei_al_tipo_rifiutati(amb):
    assert reg(3, FRIGO, valore=3.0, eseguito=True).status_code == 400
    assert reg(3, SANIF, eseguito="si").status_code == 400
    assert reg(3, MERCI, fornitore="X", prodotto="Y", merce_esito="forse").status_code == 400
    assert reg(3, ABBATTITORE, valore=3.0, durata_min=0, prodotto="Crema").status_code == 400
    assert reg(3, FRIGO, valore=3.0, chiave="corta").status_code == 400
    assert reg(3, FRIGO, valore=3.0, nota="riga\u0000nulla").status_code == 400
    assert sql(amb, "SELECT count(*) FROM haccp_registrazione")[0][0] == 0


# ═══════════════════ 4. solo in aggiunta, correzioni, non conformità ═══════════════════

def test_correzione_riga_nuova_e_originale_intatta(amb):
    r = reg(3, FRIGO, valore=9.0)
    orig = r.get_json()["registrazione"]
    prima = sql(amb, "SELECT row_to_json(r)::text FROM haccp_registrazione r WHERE id = %s", (orig["id"],))
    c = reg(3, FRIGO, valore=3.0, corregge_id=orig["id"], motivo_correzione="letto il frigo sbagliato")
    assert c.status_code == 201, c.get_json()
    cj = c.get_json()["registrazione"]
    assert cj["corregge_id"] == orig["id"] and cj["esito"] == "entro_limite" and cj["id"] != orig["id"]
    assert sql(amb, "SELECT row_to_json(r)::text FROM haccp_registrazione r WHERE id = %s", (orig["id"],)) == prima
    assert sql(amb, "SELECT count(*) FROM haccp_registrazione")[0][0] == 2
    # la non conformità dell'originale resta aperta finché qualcuno non la chiude
    oggi = _get("/v1/locali/1/haccp/oggi", 1).get_json()
    assert [n["registrazione_id"] for n in oggi["nc_aperte"]] == [orig["id"]]
    righe = {x["id"]: x for x in oggi["punti"][0]["registrazioni"]}
    assert righe[orig["id"]]["corretta_da"] == cj["id"]
    # una seconda correzione della STESSA riga: no (si corregge l'ultima)
    assert reg(3, FRIGO, valore=2.0, corregge_id=orig["id"], motivo_correzione="ancora").status_code == 409
    # correzione senza motivo, o di un altro punto: 400
    assert reg(3, FRIGO, valore=2.0, corregge_id=cj["id"]).status_code == 400
    assert reg(3, FREEZER, valore=-20.0, corregge_id=cj["id"], motivo_correzione="punto sbagliato").status_code == 400
    assert reg(3, FRIGO, valore=2.0, corregge_id=cj["id"], motivo_correzione="riletto il display").status_code == 201


def test_chiusura_nc_solo_con_azione_e_decisione(amb):
    nc = reg(3, FRIGO, valore=9.0).get_json()["nc"]["id"]
    url = "/v1/locali/1/haccp/nc/%d/chiudi" % nc
    assert _post(url, 3, {"decisione_prodotto": "bloccato", "quantita": "2 kg"}).status_code == 400
    assert _post(url, 3, {"azione_correttiva": "ok", "decisione_prodotto": "bloccato", "quantita": "2 kg"}).status_code == 400
    assert _post(url, 3, {"azione_correttiva": "spostato in altro frigo"}).status_code == 400
    assert _post(url, 3, {"azione_correttiva": "spostato in altro frigo", "decisione_prodotto": "bloccato"}).status_code == 400
    assert _post(url, 3, {"azione_correttiva": "spostato in altro frigo", "decisione_prodotto": "nessun_prodotto",
                          "quantita": "2 kg"}).status_code == 400
    # «rilasciato dopo valutazione» è una decisione dell'OSA: l'operatore no, il responsabile sì
    assert _post(url, 3, {"azione_correttiva": "misurato al cuore", "decisione_prodotto": "rilasciato_dopo_valutazione",
                          "quantita": "1 teglia"}).status_code == 403
    assert sql(amb, "SELECT count(*) FROM haccp_nc_chiusura")[0][0] == 0
    r = _post(url, 2, {"azione_correttiva": "misurato al cuore", "decisione_prodotto": "rilasciato_dopo_valutazione",
                       "quantita": "1 teglia"})
    assert r.status_code == 200 and r.get_json()["nc"]["stato"] == "chiusa"
    assert r.get_json()["nc"]["chiusa_da"]["ruolo"] == "responsabile_haccp"
    assert _post(url, 3, {"azione_correttiva": "di nuovo", "decisione_prodotto": "nessun_prodotto"}).status_code == 409
    assert _get("/v1/locali/1/haccp/oggi", 1).get_json()["nc_aperte"] == []


def test_controfirma_legata_all_impronta(amb):
    oggi = _oggi(amb)
    url = "/v1/locali/1/haccp/controfirma"
    assert _post(url, 4, {"giorno": oggi, "impronta": "a" * 64}).status_code == 409        # registro vuoto
    reg(3, FRIGO, valore=3.0)
    imp = _get("/v1/locali/1/haccp/oggi", 4).get_json()["impronta_giorno"]
    assert _post(url, 4, {"giorno": oggi, "impronta": "b" * 64}).status_code == 409        # non è ciò che ha visto
    r = _post(url, 4, {"giorno": oggi, "impronta": imp})
    assert r.status_code == 201 and r.get_json()["avviso_registrate_da_te"] == 0
    assert _post(url, 4, {"giorno": oggi, "impronta": imp}).status_code == 200              # stessa firma, una riga
    assert sql(amb, "SELECT count(*) FROM haccp_controfirma")[0][0] == 1
    reg(3, FREEZER, valore=-20.0)                                                            # il registro cambia
    f = _get("/v1/locali/1/haccp/oggi", 4).get_json()["controfirme"]
    assert len(f) == 1 and f[0]["copre_il_registro_attuale"] is False


def test_punto_disattivato_non_registra(amb):
    assert _post("/v1/locali/1/haccp/punti/%d/disattiva" % FRIGO, 2, {}).status_code == 200
    assert reg(3, FRIGO, valore=3.0).status_code == 409
    assert _post("/v1/locali/1/haccp/punti/%d/disattiva" % FRIGO, 2, {}).status_code == 409
    assert all(p["id"] != FRIGO for p in _get("/v1/locali/1/haccp/oggi", 3).get_json()["punti"])


def test_sanificazioni_tutte_fatte_un_tocco(amb):
    sql(amb, "INSERT INTO haccp_punto (locale_id, tipo, nome, frequenza, soglia_origine, creato_da) "
             "VALUES (1, 'sanificazione', 'Pavimenti', 'ogni_giorno', 'non_applicabile', 1)")
    r = _post("/v1/locali/1/haccp/sanificazioni-fatte", 3, {"chiave": chiave()})
    assert r.status_code == 200 and r.get_json()["registrate"] == 2
    r = _post("/v1/locali/1/haccp/sanificazioni-fatte", 3, {"chiave": chiave()})
    assert r.get_json()["registrate"] == 0
    assert sql(amb, "SELECT count(*), bool_and(eseguito) FROM haccp_registrazione")[0] == (2, True)


# ═══════════════════ 5. soglie: nessuna senza fonte (V1, A4) ═══════════════════

@pytest.mark.parametrize("tipo,soglia", [
    ("frigo", {"origine": "libreria", "voce": "CF-05"}),          # voce del freezer, non del frigo
    ("frigo", {"origine": "libreria", "voce": "CF-01"}),          # principio senza numero
    ("frigo", {"origine": "libreria", "voce": "OF-01"}),
    ("banco_caldo", {"origine": "libreria", "voce": "MC-01"}),     # intervallo letterale ambiguo
    ("abbattitore", {"origine": "libreria", "voce": "AB-02"}),     # vale solo dopo la convalida
    ("frigo", {"origine": "scelta_osa", "max": 5.0}),              # senza motivazione
    ("frigo", {"origine": "scelta_osa", "max": 5.0, "motivazione": "  "}),
    ("frigo", {"origine": "scelta_osa", "motivazione": "scelta interna", "misura": "prodotto"}),   # senza numero
    ("abbattitore", {"origine": "scelta_osa", "max": 10.0, "motivazione": "scelta interna", "misura": "cuore"}),
])
def test_soglia_senza_fonte_rifiutata(amb, tipo, soglia):
    r = _post("/v1/locali/1/haccp/punti", 1, {"tipo": tipo, "nome": "Prova", "soglia": soglia})
    assert r.status_code == 400 and r.get_json()["codice"] == "soglia_senza_fonte", r.get_json()
    assert sql(amb, "SELECT count(*) FROM haccp_punto")[0][0] == 8


def test_soglia_da_libreria_porta_la_fonte_e_scelta_osa_la_motivazione(amb):
    r = _post("/v1/locali/1/haccp/punti", 2, {"tipo": "frigo", "nome": "Frigo creme",
                                              "soglia": {"origine": "libreria", "voce": "CF-03"}})
    s = r.get_json()["punto"]["soglia"]
    assert s["max"] == 4.0 and s["min"] is None and s["voce"] == "CF-03"
    t = s["riferimento"]["testo"]
    assert "DPR 26.3.1980 n. 327, art. 31, settimo comma" in t and "vigenza da confermare" in t
    # secondo giro #876: la T0 dice «Matter non la chiama obbligo di legge» → mai come obbligo
    assert "che Matter non chiama obbligo di legge" in t and " · obbligo di legge · " not in t
    assert "si applica da sola al tuo tipo di attività (commercio al dettaglio)" in t
    r = _post("/v1/locali/1/haccp/punti/%d/soglia" % r.get_json()["punto"]["id"], 1,
              {"soglia": {"origine": "scelta_osa", "max": 3.0, "misura": "prodotto",
                          "motivazione": "più prudente del DPR, da convalidare"}})
    s = r.get_json()["punto"]["soglia"]
    assert s["origine"] == "scelta_osa" and s["max"] == 3.0 and s["riferimento"] is None and "prudente" in s["motivazione"]


def test_registrazione_conserva_la_soglia_di_quel_momento(amb):
    rid = reg(3, FRIGO, valore=3.5).get_json()["registrazione"]["id"]
    _post("/v1/locali/1/haccp/punti/%d/soglia" % FRIGO, 1,
          {"soglia": {"origine": "scelta_osa", "max": 3.0, "misura": "prodotto", "motivazione": "più prudente"}})
    oggi = _oggi(amb)
    righe = _get("/v1/locali/1/haccp/registro?dal=%s&al=%s" % (oggi, oggi), 1).get_json()["registrazioni"]
    assert righe[0]["id"] == rid and righe[0]["soglia"]["voce"] == "CF-03" and righe[0]["soglia"]["max"] == 4.0
    nuova = reg(3, FRIGO, valore=9.0).get_json()["registrazione"]["soglia"]
    assert nuova["origine"] == "scelta_osa" and nuova["max"] == 3.0


def test_libreria_rifiuta_voce_adottabile_senza_fonte_o_numero(tmp_path, monkeypatch):
    dati = json.load(open(LIB.PERCORSO, encoding="utf-8"))
    for guasto in ("fonte", "valore", "etichetta"):
        d = json.loads(json.dumps(dati))
        v = [x for x in d["voci"] if x["id"] == "CF-03"][0]
        if guasto == "fonte":
            v["fonti"] = []
        elif guasto == "valore":
            v["valore"] = "4 circa"
        else:
            v["etichetta"] = "SCELTA DELL'OSA"
        p = tmp_path / ("lib-%s.json" % guasto)
        p.write_text(json.dumps(d, ensure_ascii=False), encoding="utf-8")
        with pytest.raises(LIB.LibreriaNonValida):
            LIB.carica(str(p))
    # la libreria vera è quella attesa (md5) e ogni voce adottabile ha numero, operatore, etichetta e fonte
    voci = LIB.carica()
    for tipo, conf in LIB.TIPI_PUNTO.items():
        for vid in conf["adottabili"]:
            LIB.controlla_adottabile(voci[vid])


def test_libreria_alterata_503_e_niente_scritto(amb, monkeypatch):
    monkeypatch.setattr(LIB, "MD5_ATTESO", "0" * 32)
    monkeypatch.setattr(LIB, "_CACHE", {})
    r = _post("/v1/locali/1/haccp/punti", 1, {"tipo": "frigo", "nome": "Frigo", "soglia": {"origine": "libreria",
                                                                                          "voce": "CF-03"}})
    assert r.status_code == 503
    assert _get("/v1/locali/1/haccp/libreria", 1).status_code == 503
    assert sql(amb, "SELECT count(*) FROM haccp_punto")[0][0] == 8


# ═══════════════════ 6. giorno in Europe/Rome ═══════════════════

def test_giorno_calcolato_in_europe_rome(amb):
    for quando in ("2026-12-28T22:59:00Z", "2026-12-28T23:00:00Z", "2026-07-15T21:59:00Z", "2026-07-15T22:00:00Z"):
        sql(amb, "INSERT INTO haccp_registrazione (locale_id, punto_id, membro_id, tipo, registrata_il, valore, "
                 "soglia_origine, soglia_max, libreria_voce, fonte_testo, misura, contesto_testo, esito, chiave) "
                 "SELECT 1, 1, 3, 'temperatura', %s, 3.0, soglia_origine, soglia_max, libreria_voce, fonte_testo, "
                 "misura, contesto_testo, 'entro_limite', %s FROM haccp_punto "
                 "WHERE id = 1", (quando, chiave()))
    giorni = [r[0].isoformat() for r in sql(amb, "SELECT giorno FROM haccp_registrazione ORDER BY id")]
    assert giorni == ["2026-12-28", "2026-12-29", "2026-07-15", "2026-07-16"]
    j = _get("/v1/locali/1/haccp/registro?dal=2026-12-29&al=2026-12-29", 5).get_json()
    assert [r["ora_locale"] for r in j["registrazioni"]] == ["2026-12-29 00:00"]
    assert j["registrazioni"][0]["registrata_il"].startswith("2026-12-28T23:00:00")


@pytest.mark.parametrize("qs", ["dal=2026-12-01", "dal=2026-12-10&al=2026-12-01", "dal=2025-01-01&al=2026-12-31",
                                "dal=2026-13-01&al=2026-12-31", "dal=ieri&al=oggi"])
def test_periodo_non_valido_400(amb, qs):
    for fmt in ("registro", "export.pdf", "export.csv"):
        assert _get("/v1/locali/1/haccp/%s?%s" % (fmt, qs), 1).status_code == 400


# ═══════════════════ 7. PDF, CSV, impronta (A9), parole vietate (A10) ═══════════════════

def _testo_pdf(dati):
    """Testo delle pagine del PDF: con pypdf se c'è, altrimenti dai flussi non compressi del file
    (il PDF si genera con pageCompression=0 e font standard: le stringhe sono leggibili)."""
    try:
        import pypdf
        import io
        return [p.extract_text() for p in pypdf.PdfReader(io.BytesIO(dati)).pages]
    except ImportError:
        flussi = re.findall(rb"stream\r?\n(.*?)\r?\nendstream", dati, re.S)
        pagine = []
        for f in flussi:
            try:
                f = zlib.decompress(f)
            except zlib.error:
                pass
            if b"BT" in f:
                # frammenti Tj della stessa riga uniti senza spazio; a capo (T*, Td, ET) = spazio
                pezzi = [_stringa_pdf(m.group(1)) if m.group(1) is not None else " " for m in
                         re.finditer(rb"\(((?:\\.|[^\\)])*)\)\s*Tj|T\*|\bTd\b|\bET\b", f, re.S)]
                pagine.append("".join(pezzi))
        return pagine


def _stringa_pdf(b):
    """Stringa letterale di un flusso PDF: \\( \\) \\\\ e ottali \\ddd (cp1252)."""
    out, i = bytearray(), 0
    while i < len(b):
        if b[i:i + 1] == b"\\":
            m = re.match(rb"[0-7]{1,3}", b[i + 1:i + 4])
            if m:
                out.append(int(m.group(0), 8))
                i += 1 + len(m.group(0))
                continue
            out += b[i + 1:i + 2]
            i += 2
            continue
        out += b[i:i + 1]
        i += 1
    return out.decode("cp1252", "replace")


def _riempi(amb):
    reg(3, FRIGO, valore=3.5)
    nc = reg(3, FRIGO, valore=9.0, nota="=HYPERLINK(\"http://x.example\")").get_json()["nc"]["id"]
    reg(3, FREEZER, valore=-18.0)
    reg(3, MERCI, fornitore="+Latteria", prodotto="@Panna", merce_esito="respinto", valore=7.5)
    reg(3, SANIF, eseguito=True)
    _post("/v1/locali/1/haccp/nc/%d/chiudi" % nc, 3, {"azione_correttiva": "spostato <b>tutto</b> nel frigo 2",
                                                      "decisione_prodotto": "smaltito", "quantita": "3 vaschette"})
    for i in range(45):                                   # per avere più pagine
        reg(3, FREEZER, valore=-20.0 - (i % 5))


def test_pdf_avvertenza_impronta_e_fonti_su_ogni_pagina(amb):
    _riempi(amb)
    oggi = _oggi(amb)
    j = _get("/v1/locali/1/haccp/registro?dal=%s&al=%s" % (oggi, oggi), 5).get_json()
    r = _get("/v1/locali/1/haccp/export.pdf?dal=%s&al=%s" % (oggi, oggi), 5)     # anche il consulente esporta
    assert r.status_code == 200 and r.headers["Content-Type"] == "application/pdf"
    assert r.headers["Cache-Control"] == "no-store" and r.headers["X-Registro-Impronta"] == j["impronta"]
    assert r.data[:5] == b"%PDF-"
    pagine = _testo_pdf(r.data)
    assert len(pagine) >= 2
    for t in pagine:
        piatto = re.sub(r"\s+", " ", t)
        assert j["impronta"] in piatto.replace(" ", "") or j["impronta"] in piatto
        assert "Matter non giudica la regolarit" in piatto
    tutto = re.sub(r"\s+", " ", " ".join(pagine))
    assert "DPR 26.3.1980 n. 327, art. 31, settimo comma" in tutto                 # fonte della soglia del frigo
    assert "D.Lgs 27.1.1992 n. 110" in tutto                                       # fonte della soglia del freezer
    assert "Scelta dell'OSA (da convalidare)" in tutto and "da stabilire dall'OSA, con convalida" in tutto
    assert "<b>" in tutto                                                           # testo dell'utente, mai markup
    # A9: i valori del PDF sono quelli del JSON
    for x in j["registrazioni"][:5]:
        assert str(x["id"]) in tutto and x["ora_locale"] in tutto
    assert "9,0" in tutto and "-18,0" in tutto and "3 vaschette" in tutto


def test_csv_neutralizza_formule_e_porta_l_impronta(amb):
    _riempi(amb)
    oggi = _oggi(amb)
    j = _get("/v1/locali/1/haccp/registro?dal=%s&al=%s" % (oggi, oggi), 4).get_json()
    r = _get("/v1/locali/1/haccp/export.csv?dal=%s&al=%s" % (oggi, oggi), 4)
    assert r.status_code == 200 and r.headers["Content-Type"].startswith("text/csv")
    testo = r.data.decode("utf-8-sig")
    assert j["impronta"] in testo.splitlines()[1]
    assert "'=HYPERLINK" in testo and "'+Latteria" in testo and "'@Panna" in testo
    assert ";=HYPERLINK" not in testo and ";+Latteria" not in testo and ";@Panna" not in testo
    assert ";-18,0;" in testo                                                       # i numeri restano numeri
    assert RH.cella_csv("-18,0") == "-18,0" and RH.cella_csv("-x") == "'-x" and RH.cella_csv("\tA") == "'\tA"


def test_impronta_uguale_in_pagina_json_e_file_e_stabile(amb):
    _riempi(amb)
    oggi = _oggi(amb)
    a = _get("/v1/locali/1/haccp/registro?dal=%s&al=%s" % (oggi, oggi), 1).get_json()["impronta"]
    b = _get("/v1/locali/1/haccp/oggi", 3).get_json()["impronta_giorno"]
    c = _get("/v1/locali/1/haccp/export.csv?dal=%s&al=%s" % (oggi, oggi), 5).headers["X-Registro-Impronta"]
    assert a == b == c
    # la cancellazione di un account (email sparisce) non cambia l'impronta
    sql(amb, "UPDATE locale_membro SET user_id = NULL, stato = 'account_cancellato', al = now() WHERE user_id = 3")
    assert _get("/v1/locali/1/haccp/registro?dal=%s&al=%s" % (oggi, oggi), 1).get_json()["impronta"] == a
    reg(2, FRIGO, valore=3.0)
    assert _get("/v1/locali/1/haccp/registro?dal=%s&al=%s" % (oggi, oggi), 1).get_json()["impronta"] != a


NOME_DEL_CASO = re.compile(r"non[ -]conformit\w*|no conformidad(es)?", re.I)
VIETATE = re.compile(r"conform|a norma|certificat|sostituisce|compliant|compliance|certified|replaces|"
                     r"sustituye|cumple la normativa", re.I)


def test_nessuna_parola_vietata_v3_nei_testi(amb):
    import os
    radice = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    pagina = open(os.path.join(radice, "templates", "haccp-oggi.html"), encoding="utf-8").read()
    testi = re.findall(r'(?:it|en|es):"([^"]*)"', pagina)
    assert len(testi) > 100
    trovate = [t for t in testi if VIETATE.search(NOME_DEL_CASO.sub("", t))]
    assert trovate == []
    modulo = " ".join([RH.AVVERTENZA] + list(RH.ESITI_IT.values()) + list(RH.DECISIONI_IT.values())
                      + [v[l] for v in RH._TESTI_T2.values() for l in ("it", "en", "es")])
    assert not VIETATE.search(NOME_DEL_CASO.sub("", modulo))
    # falso positivo dichiarato (TEST-8): «non conformità» è il nome del caso (registro delle non
    # conformità), non una dichiarazione di conformità; tutto il resto con «conform…» è vietato
    assert VIETATE.search(NOME_DEL_CASO.sub("", "locale conforme")) and VIETATE.search("compliant")
    assert not VIETATE.search(NOME_DEL_CASO.sub("", "Non conformità aperte · non-conformity · no conformidades"))


def test_cancellazione_account_il_registro_resta_al_locale(amb):
    """M8: l'operatore cancella l'account; registrazioni, non conformità e chiusure restano al locale,
    con il ruolo di allora e «account cancellato» al posto dell'email; l'impronta non cambia."""
    from cancellazione_account import cancella_dati_account
    nc = reg(3, FRIGO, valore=9.0).get_json()["nc"]["id"]
    _post("/v1/locali/1/haccp/nc/%d/chiudi" % nc, 3, {"azione_correttiva": "spostato in altro frigo",
                                                      "decisione_prodotto": "nessun_prodotto"})
    oggi = _oggi(amb)
    prima = _get("/v1/locali/1/haccp/registro?dal=%s&al=%s" % (oggi, oggi), 1).get_json()
    c = amb()
    cancella_dati_account(c.cursor(), 3)
    c.commit()
    c.close()
    assert sql(amb, "SELECT count(*) FROM utenti WHERE id = 3")[0][0] == 0
    dopo = _get("/v1/locali/1/haccp/registro?dal=%s&al=%s" % (oggi, oggi), 1).get_json()
    assert dopo["impronta"] == prima["impronta"] and len(dopo["registrazioni"]) == 1
    chi = dopo["registrazioni"][0]["chi"]
    assert chi == {"ruolo": "operatore", "email_mascherata": None, "account_cancellato": True}
    assert dopo["non_conformita"][0]["chiusa_da"]["account_cancellato"] is True
    assert "account cancellato" in RH.testo_chi(chi)


# ═══════════════════ 8. GET senza scritture, 503 ═══════════════════

def test_get_non_scrivono(amb):
    """I GET non scrivono nei registri né negli altri contatori. Uniche scritture dichiarate: i
    contatori degli export, della persona e del locale (P2-6 #876 e secondo giro)."""
    _riempi(amb)
    oggi = _oggi(amb)
    altri = "SELECT count(*) FROM locale_limiti WHERE chiave NOT LIKE 'esporta:%' AND chiave NOT LIKE 'espersona:%'"
    prima = _impronta_dati(amb), sql(amb, altri)[0][0]
    for url in ("/v1/locali/1/haccp/oggi", "/v1/locali/1/haccp/libreria",
                "/v1/locali/1/haccp/registro?dal=%s&al=%s" % (oggi, oggi),
                "/v1/locali/1/haccp/export.pdf?dal=%s&al=%s" % (oggi, oggi),
                "/v1/locali/1/haccp/export.csv?dal=%s&al=%s" % (oggi, oggi), "/v1/locali/1/haccp/oggi?giorno=2026-01-01"):
        assert _get(url, 5).status_code == 200, url
    assert (_impronta_dati(amb), sql(amb, altri)[0][0]) == prima
    assert sql(amb, "SELECT chiave, conteggio FROM locale_limiti WHERE chiave LIKE 'esp%' ORDER BY chiave") == [
        ("espersona:5", 2), ("esporta:1", 2)]


def test_senza_tabelle_t2_503(pg_haccp, monkeypatch):  # noqa: F811
    nuova = db_t1(pg_haccp, "t2senza")

    def chiudi(conn):
        conn.close()
    for mod in (dbmod, auth):
        monkeypatch.setattr(mod, "_get_conn", nuova)
        monkeypatch.setattr(mod, "_release_conn", chiudi)
    monkeypatch.setattr(config, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setattr(auth, "DATABASE_URL", "postgres://test-locale")
    monkeypatch.setenv(PL.VAR_CHIAVE, CHIAVE_FINTA)
    h = auth._hash_pw("password-finta-123")
    sql(nuova, "INSERT INTO utenti (email, password_h) VALUES (%s, %s)", (EMAIL[1], h))
    sql(nuova, "INSERT INTO sessioni (token, user_id) VALUES (%s, 1)", (SESS[1],))
    sql(nuova, "INSERT INTO locale (nome, tipo_attivita, creato_da) VALUES ('Forno A', 'bar', 1)")
    sql(nuova, "INSERT INTO locale_membro (locale_id, user_id, ruolo) VALUES (1, 1, 'titolare_osa')")
    assert _get("/v1/locali/1/haccp/oggi", 1).status_code == 503
    assert reg(1, 1, valore=3.0).status_code == 503


def test_nessun_collegamento_pubblico_alla_pagina_oggi():
    """UI-2: nessuna pagina o script porta a /haccp/oggi (come /account/persone nella T1)."""
    import pathlib
    radice = pathlib.Path(__file__).resolve().parent.parent
    trovati = [str(p) for cartella in ("templates", "static") for p in (radice / cartella).rglob("*")
               if p.is_file() and p.suffix in (".html", ".js", ".json") and p.name != "haccp-oggi.html"
               and "/haccp/oggi" in p.read_text(errors="replace")]
    assert trovati == []


def test_pagina_oggi_guscio_senza_dati():
    r = _cl().get("/haccp/oggi")
    assert r.status_code == 200 and r.headers["Cache-Control"] == "no-store"
    assert r.headers["X-Frame-Options"] == "DENY" and "noindex" in r.headers["X-Robots-Tag"]
    assert b"/v1/locali/" in r.data
