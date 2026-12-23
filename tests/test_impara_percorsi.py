"""Impara, percorsi per disciplina e conteggi della griglia (collaudo 22/12, sezione Impara).

Prima: la griglia contava i nodi per dominio (69 lezioni) mentre il percorso ne serviva un
altro elenco (188); il percorso Panificazione conteneva HACCP, Anisakis e «L'equilibrio del
cocktail» (lezione 16) perché la lista PRIORITA li elencava e nessuno guardava il dominio.
Dopo: n_lezioni della griglia = lunghezza del percorso = «Lezione N di M»; nel percorso entrano
solo fenomeni della disciplina, trasversali («trasversale», «cross») o non assegnati («matter»).
Grafo finto in sqlite che riproduce il caso di produzione. Nessuna scrittura, nessuna AI."""
import json
import sqlite3

import flask
import pytest

import routes.lezione as RL

# (id, dominio) — stessi id e domini visti in produzione il 22/12
PANIF = [("fen-fermentazione", "trasversale"), ("fen-maglia-glutinica", "matter"),
         ("fen-lievito-madre", "panificazione"), ("fen-haccp", "tecnologie"),
         ("fen-anisakis", "tecnologie"), ("fen-equilibrio-cocktail", "bar"),
         ("fen-carbonatazione", "bar"), ("fen-pasta-acqua", "cucina"),
         ("fen-viscosita", "cross"), ("fen-idratazione", "Panificazione")]
BAR = [("fen-diluizione", "bar"), ("fen-concentrazione", "trasversale"),
       ("fen-luppolo", "birra"), ("fen-fermentazione-alcolica", "vino")]
VINO = [("fen-malolattica", "bar"), ("fen-solforosa", "matter"), ("fen-ossidazione", "trasversale")]
# nodi di dominio panificazione che NON sono in nessun percorso: la vecchia griglia li contava
ORFANI = [("fen-orfano-1", "panificazione"), ("fen-orfano-2", "bar")]

ESTRANEI_PANIF = {"fen-haccp", "fen-anisakis", "fen-equilibrio-cocktail", "fen-carbonatazione",
                  "fen-pasta-acqua"}
AMMESSI = {"trasversale", "cross", "matter", ""}


def _grafo(path):
    db = sqlite3.connect(path)
    db.executescript(open("grafo/schema.sql").read().replace("JSONB", "TEXT"))
    nodi = {}
    for disc, voci in (("panificazione", PANIF), ("bar", BAR), ("vino", VINO)):
        db.execute("INSERT INTO nodes VALUES (?,?,?,?,?)", ("prod-" + disc, "Prodotto", disc, disc, "{}"))
        for fid, dom in voci:
            nodi[fid] = dom
            db.execute("INSERT INTO edges VALUES (?,?,?,?)", (fid, "prod-" + disc, "si_manifesta_in", "{}"))
    for fid, dom in list(nodi.items()) + ORFANI:
        db.execute("INSERT INTO nodes VALUES (?,?,?,?,?)",
                   (fid, "Fenomeno", fid.replace("fen-", "").replace("-", " ").capitalize(), dom,
                    json.dumps({"scheda": "Testo della lezione."})))
    db.commit(); db.close()


@pytest.fixture()
def client(tmp_path, monkeypatch):
    path = str(tmp_path / "grafo.db")
    _grafo(path)

    def carica():
        c = sqlite3.connect(path, check_same_thread=False)
        c.row_factory = sqlite3.Row
        return c
    monkeypatch.setattr(RL, "carica_grafo", carica)
    monkeypatch.setattr(RL, "_lezione_cache", {})
    monkeypatch.setattr(RL, "DATABASE_URL", "")
    app = flask.Flask("prova_impara")
    app.register_blueprint(RL.bp)
    return app.test_client()


def _percorso(client, disc):
    d = client.get("/v1/disciplina/" + disc).get_json()
    return d["fenomeni"]


def test_conteggi_della_griglia_uguali_ai_percorsi(client):
    griglia = client.get("/v1/discipline").get_json()["discipline"]
    assert [g["id"] for g in griglia][:3] == ["bar", "panificazione", "cucina"]
    for g in griglia:
        lezioni = _percorso(client, g["id"])
        assert g["n_lezioni"] == len(lezioni), g
        if lezioni:
            ultima = client.get("/lezione/%s/0" % g["id"]).get_json()
            assert ultima["totale_passi"] == g["n_lezioni"], g


def test_panificazione_senza_lezioni_di_altri_mestieri(client):
    ids = [f["id"] for f in _percorso(client, "panificazione")]
    assert not (set(ids) & ESTRANEI_PANIF), ids
    # restano: la disciplina (anche scritta con la maiuscola), i trasversali, i non assegnati
    assert {"fen-fermentazione", "fen-maglia-glutinica", "fen-lievito-madre", "fen-viscosita",
            "fen-idratazione"} <= set(ids)


def test_ogni_lezione_servita_e_della_disciplina_o_trasversale(client):
    for disc in ("panificazione", "bar", "vino"):
        tot = client.get("/lezione/%s/0" % disc).get_json()["totale_passi"]
        for step in range(tot):
            f = client.get("/lezione/%s/%d" % (disc, step)).get_json()["fenomeno"]
            dom = (f["dominio"] or "").lower()
            assert dom == disc or dom in AMMESSI, (disc, step, f["id"], dom)


def test_alias_e_regola(client):
    assert RL._dominio_ammesso("panificazione", "bakery")
    assert RL._dominio_ammesso("caffetteria", "caffe")
    assert RL._dominio_ammesso("bar", "cross") and RL._dominio_ammesso("bar", None)
    assert not RL._dominio_ammesso("panificazione", "bar")
    assert not RL._dominio_ammesso("panificazione", "tecnologie")
    # anche passando dall'alias «bakery» non entra nulla di un altro mestiere
    assert not ({f["id"] for f in _percorso(client, "bakery")} & ESTRANEI_PANIF)


def test_liste_priorita_senza_id_di_altri_mestieri():
    """Il codice non elenca più HACCP/cocktail in panificazione né vino/birra/caffè in pasticceria."""
    src = open("routes/lezione.py", encoding="utf-8").read()
    riga = [r for r in src.splitlines() if r.strip().startswith('"panificazione":[')][0]
    for fid in ("fen-haccp", "fen-anisakis", "fen-equilibrio-cocktail", "fen-shakerare-mescolare",
                "fen-ghiaccio\"", "fen-carbonatazione"):
        assert fid not in riga, fid
    riga = [r for r in src.splitlines() if r.strip().startswith('"pasticceria":')][0]
    for fid in ("fen-tannini-vino", "fen-luppolo", "fen-macinatura-caffe", "fen-fermentazione-alcolica"):
        assert fid not in riga, fid
