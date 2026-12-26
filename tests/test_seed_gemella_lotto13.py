# -*- coding: utf-8 -*-
"""LOTTO 13 — seed gemella: le rotte admin che riscrivono righe già presenti non devono annullare
il lotto dati 13 quando si rilanciano.
- /admin/protocolli/applica-bersagli riscriveva SEMPRE bersaglio, variabile_critica, il_punto e
  bersaglio_fonte dai file data/bersagli_*.json: 13a (prot-maionese-classica-emulsionata) e 13c
  (11 protocolli con «diluizione ~20–25% (dal motore cocktail)») tornavano al valore vecchio.
- /admin/importa-biodiversita cercava il nome esatto e /admin/aggiungi-territorio rimetteva la
  regione al nodo con quel nome: 13e (regione tolta al doppione ing-/bio-) tornava indietro.
Database finto in memoria: nessun Postgres, nessuna rete, nessuna AI."""
import json

import flask
import pytest

import atlante_doppioni as ad

IDS_13A = {"prot-maionese-classica-emulsionata"}
IDS_13C = {"ric-iba-angel-face", "ric-iba-dry-martini", "prot-old-fashioned", "prot-boulevardier-classico",
           "prot-sazerac-rivisitato", "ric-iba-martinez", "ric-iba-cardinale", "ric-iba-french-connection",
           "ric-iba-hanky-panky", "ric-iba-stinger", "ric-iba-tipperary"}
COPPIE_13E = [  # (nome del nodo ing-*, nome della voce del seed bio-*), proposta lotto 13 sez. 5a
    ("Fico bianco del Cilento DOP", "Fico Bianco del Cilento"),
    ("Limone di Sorrento IGP", "Limone di Sorrento"),
    ("Mozzarella di Bufala Campana DOP", "Mozzarella di Bufala Campana"),
    ("Limone di Amalfi (sfusato)", "Limone Costa d'Amalfi"),
    ("Arancia rossa di Sicilia IGP", "Arancia Rossa di Sicilia"),
    ("Nduja di Spilinga", "'Nduja di Spilinga"),
    ("Basilico genovese DOP", "Basilico Genovese"),
]


# ── database finto ────────────────────────────────────────────────────────────

class DB:
    def __init__(self, nodi):
        self.nodi = {nid: {"name": n, "type": t, "data": dict(d)} for nid, n, t, d in nodi}
        self.scritture = []


class Cur:
    def __init__(self, db):
        self.db, self._r = db, []

    def execute(self, sql, p=()):
        q = " ".join(sql.split())
        nodi = self.db.nodi
        if q.startswith("SELECT id, name, (data ? 'regione') FROM nodes"):
            self._r = [(i, v["name"], "regione" in v["data"]) for i, v in nodi.items()
                       if v["type"] in ("Ingrediente", "Prodotto")]
        elif q.startswith("SELECT data FROM nodes WHERE id=%s AND type='Protocollo'"):
            v = nodi.get(p[0])
            self._r = [(dict(v["data"]),)] if v and v["type"] == "Protocollo" else []
        elif q.startswith("SELECT id, data FROM nodes WHERE LOWER(name)=LOWER(%s)"):
            self._r = [(i, dict(v["data"])) for i, v in nodi.items() if v["name"].lower() == p[0].lower()][:1]
        elif q.startswith("UPDATE nodes SET data=%s WHERE id=%s"):
            nodi[p[1]]["data"] = json.loads(p[0]); self.db.scritture.append(p[1])
        elif q.startswith("UPDATE nodes SET data = COALESCE(data,'{}'::jsonb) || %s::jsonb WHERE id=%s"):
            nodi[p[1]]["data"].update(json.loads(p[0])); self.db.scritture.append(p[1])
        elif q.startswith("INSERT INTO nodes (id,type,name,domain,data)"):
            nid, nome, _dom, pj = p
            if nid in nodi:
                nodi[nid]["data"].update(json.loads(pj))
            else:
                nodi[nid] = {"name": nome, "type": "Prodotto", "data": json.loads(pj)}
            self.db.scritture.append(nid)
        else:
            raise AssertionError("query non prevista nel test: " + q)

    def fetchone(self):
        return self._r[0] if self._r else None

    def fetchall(self):
        return list(self._r)

    def close(self):
        pass


class Conn:
    def __init__(self, db):
        self.db = db

    def cursor(self):
        return Cur(self.db)

    def commit(self):
        pass

    def rollback(self):
        pass

    def close(self):
        pass


@pytest.fixture
def app_admin(monkeypatch):
    import psycopg2
    import routes.admin_migrazioni as am
    import routes.importa_biodiversita as ib
    stato = {"db": None}
    monkeypatch.setenv("DATABASE_URL", "postgresql://finto/finto")
    monkeypatch.setattr(psycopg2, "connect", lambda *a, **k: Conn(stato["db"]))
    monkeypatch.setattr(am, "_admin_ok", lambda req: True)
    monkeypatch.setattr(ib, "_admin_ok", lambda req: True)
    monkeypatch.setattr(ib, "_get_conn", lambda: Conn(stato["db"]))
    monkeypatch.setattr(ib, "_release_conn", lambda c: None)
    app = flask.Flask(__name__)
    app.register_blueprint(am.bp)
    app.register_blueprint(ib.bp_importa_biodiversita)
    stato["client"] = app.test_client()
    return stato


# ── 13a / 13c: applica-bersagli ───────────────────────────────────────────────

def _voci_bersagli():
    import glob
    voci = []
    for fp in sorted(glob.glob("data/bersagli_*.json")):
        with open(fp, encoding="utf-8") as f:
            voci.extend(json.load(f)["bersagli"])
    return voci


def test_le_voci_del_lotto_13_sono_segnate_e_solo_quelle():
    segnate = {v["id"] for v in _voci_bersagli() if v.get("gestito_da_lotto")}
    assert segnate == IDS_13A | IDS_13C
    assert {v.get("gestito_da_lotto") for v in _voci_bersagli() if v.get("gestito_da_lotto")} == {"13"}


def test_applica_bersagli_non_riscrive_i_protocolli_del_lotto(app_admin):
    corretto = {"bersaglio": {}, "bersaglio_fonte": "valore scritto dal lotto 13", "il_punto": {"tipo": "segnale"}}
    nodi = [(pid, pid, "Protocollo", corretto) for pid in IDS_13A | IDS_13C]
    nodi.append(("prot-amaretto-sour-rivisitato", "Amaretto Sour", "Protocollo", {}))
    app_admin["db"] = DB(nodi)
    r = app_admin["client"].get("/admin/protocolli/applica-bersagli")
    d = r.get_json()
    assert {x["id"] for x in d["saltati_lotto"]} == IDS_13A | IDS_13C
    for pid in IDS_13A | IDS_13C:
        assert app_admin["db"].nodi[pid]["data"] == corretto, pid
    # le altre voci si applicano come prima
    assert "prot-amaretto-sour-rivisitato" in app_admin["db"].scritture
    assert app_admin["db"].nodi["prot-amaretto-sour-rivisitato"]["data"]["bersaglio"]["valore"] == "pH ~3.2"


# ── 13e: Atlante ──────────────────────────────────────────────────────────────

@pytest.mark.parametrize("nome_ing,nome_bio", COPPIE_13E)
def test_le_sette_coppie_hanno_la_stessa_chiave(nome_ing, nome_bio):
    assert ad.chiave_atlante(nome_ing) == ad.chiave_atlante(nome_bio) != ""


def test_nomi_diversi_restano_diversi():
    assert ad.chiave_atlante("Limone di Sorrento IGP") != ad.chiave_atlante("Limone Costa d'Amalfi")
    assert ad.chiave_atlante("Mozzarella di Bufala Campana DOP") != ad.chiave_atlante("Mozzarella")
    assert ad.chiave_atlante("Pomodoro San Marzano DOP") == "pomodoro san marzano"


def _seed_voce(nome):
    with open("data/biodiversita_seed.json", encoding="utf-8") as f:
        return [v for v in json.load(f) if v.get("nome") == nome]


def test_importa_biodiversita_non_rimette_la_regione_al_doppione(app_admin):
    # dopo il lotto 13e: il nodo tenuto (qui ing-) ha la regione, il doppione bio- no
    assert _seed_voce("Fico Bianco del Cilento")
    app_admin["db"] = DB([
        ("ing-fico-bianco-del-cilento-dop", "Fico bianco del Cilento DOP", "Ingrediente",
         {"regione": "Campania", "categoria": "frutta essiccata"}),
        ("bio-fico-bianco-del-cilento", "Fico Bianco del Cilento", "Prodotto", {"categoria": "frutta essiccata"}),
    ])
    d = app_admin["client"].get("/admin/importa-biodiversita?esegui=1").get_json()
    assert "regione" not in app_admin["db"].nodi["bio-fico-bianco-del-cilento"]["data"]
    assert app_admin["db"].nodi["ing-fico-bianco-del-cilento-dop"]["data"]["regione"] == "Campania"
    voce = [v for v in d["per_voce"] if v["nome"] == "Fico Bianco del Cilento"][0]
    assert voce["nodo"] == "ing-fico-bianco-del-cilento-dop"
    # nessun terzo nodo creato
    assert not [i for i in app_admin["db"].nodi if "fico-bianco" in i and i not in
                ("ing-fico-bianco-del-cilento-dop", "bio-fico-bianco-del-cilento")]


def test_importa_biodiversita_tenuto_il_bio(app_admin):
    # caso opposto: il lotto tiene bio- e toglie la regione a ing-
    app_admin["db"] = DB([
        ("ing-limone-di-amalfi-sfusato", "Limone di Amalfi (sfusato)", "Ingrediente", {}),
        ("bio-limone-costa-d-amalfi", "Limone Costa d'Amalfi", "Prodotto", {"regione": "Campania"}),
    ])
    app_admin["client"].get("/admin/importa-biodiversita?esegui=1")
    assert "regione" not in app_admin["db"].nodi["ing-limone-di-amalfi-sfusato"]["data"]
    assert app_admin["db"].nodi["bio-limone-costa-d-amalfi"]["data"]["regione"] == "Campania"


def test_importa_biodiversita_prima_del_lotto_come_prima(app_admin):
    # oggi tutti e due hanno la regione: vince il nome identico, come la ricerca di prima
    app_admin["db"] = DB([
        ("ing-limone-di-sorrento-igp", "Limone di Sorrento IGP", "Ingrediente", {"regione": "Campania"}),
        ("bio-limone-di-sorrento", "Limone di Sorrento", "Prodotto", {"regione": "Campania"}),
    ])
    d = app_admin["client"].get("/admin/importa-biodiversita").get_json()   # anteprima
    voce = [v for v in d["per_voce"] if v["nome"] == "Limone di Sorrento"][0]
    assert voce["nodo"] == "bio-limone-di-sorrento"
    assert app_admin["db"].scritture == []                                  # DRY-RUN non scrive


def test_importa_biodiversita_riconosce_il_nome_senza_dop(app_admin):
    # database nuovo: il nodo ing-* c'è già senza regione, il seed non crea più un bio-* accanto
    app_admin["db"] = DB([("ing-mozzarella-di-bufala-campana-dop", "Mozzarella di Bufala Campana DOP",
                           "Ingrediente", {})])
    app_admin["client"].get("/admin/importa-biodiversita?esegui=1")
    assert "bio-mozzarella-di-bufala-campana" not in app_admin["db"].nodi
    assert app_admin["db"].nodi["ing-mozzarella-di-bufala-campana-dop"]["data"]["regione"] == "Campania"


def test_aggiungi_territorio_salta_il_doppione(app_admin):
    app_admin["db"] = DB([
        ("ing-arancia-rossa-di-sicilia-igp", "Arancia rossa di Sicilia IGP", "Ingrediente", {}),
        ("bio-arancia-rossa-di-sicilia", "Arancia Rossa di Sicilia", "Prodotto", {"regione": "Sicilia"}),
        ("ing-pomodoro-san-marzano", "Pomodoro San Marzano DOP", "Ingrediente", {}),
    ])
    d = app_admin["client"].get("/admin/aggiungi-territorio").get_json()
    assert "regione" not in app_admin["db"].nodi["ing-arancia-rossa-di-sicilia-igp"]["data"]
    assert {"nome": "Arancia rossa di Sicilia IGP", "nodo": "ing-arancia-rossa-di-sicilia-igp"} in d["saltati_doppione"]
    # un nodo senza doppione riceve la regione come prima
    assert app_admin["db"].nodi["ing-pomodoro-san-marzano"]["data"]["regione"] == "Campania"
