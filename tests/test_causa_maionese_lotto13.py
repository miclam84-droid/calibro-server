# LOTTO 13 (giro 23/12) — Causa: «la mia maionese impazzisce» non deve agganciare protocolli di
# un'altra disciplina per una parola generica («separa» → chiarificazione del vino, «pH troppo alto»).
# Funzioni pure, niente DB. Le diagnosi qui sotto sono copiate dalle GET pubbliche
# /v1/protocollo/<id> del 23/12 (stesso testo, stessa disciplina).
from routes.api import (_parole_sintomo, _rilevanza_patrimonio, _cause_dal_patrimonio,
                        _togli_segnaposto_sensori)

PROTOCOLLI = [
    ("Chiarificazione", {"disciplina": "vino", "diagnosi": [
        {"sintomo": "la caseina non si separa", "causa": "pH troppo alto",
         "correzione": "aggiungere acido per abbassare il pH"},
        {"sintomo": "gusto acido eccessivo", "causa": "pH troppo basso",
         "correzione": "aggiungere una base per alzare il pH"}]}),
    ("Maionese al curry", {"disciplina": "cucina", "diagnosi": [
        {"sintomo": "maionese rotta e non omogenea", "causa": "olio supera i 60°C durante l'emulsione",
         "correzione": "mantenere la temperatura dell'olio sotto i 60°C"}]}),
    ("Maionese al tartufo", {"disciplina": "cucina", "diagnosi": [
        {"sintomo": "maionese non emulsionata", "causa": "ingredienti troppo freddi",
         "correzione": "portare gli ingredienti a temperatura ambiente"}]}),
    ("Maionese classica emulsionata", {"disciplina": "cucina", "diagnosi": [
        {"sintomo": "emulsione rotta", "causa": "olio aggiunto troppo velocemente",
         "correzione": "aggiungere l'olio più lentamente"}]}),
    ("Sacher Torte", {"disciplina": "pasticceria", "diagnosi": [
        {"sintomo": "cioccolato che si separa", "causa": "temperatura troppo alta",
         "correzione": "raffreddare il cioccolato e mescolare per riunire gli ingredienti"}]}),
    ("Baccalà Mantecato al Peperoncino", {"disciplina": "cucina", "diagnosi": [
        {"sintomo": "baccalà separato e grumoso", "causa": "temperatura dell'olio superiore a 60°C",
         "correzione": "ridurre la temperatura dell'olio sotto i 60°C"}]}),
    ("Brodetto all'anconetana", {"disciplina": "cucina", "diagnosi": [
        {"sintomo": "pesce assorbe olio", "causa": "temperatura troppo bassa",
         "correzione": "aumentare la temperatura dell'olio"}]}),
    ("Gnocco Fritto all'Olio di Tartufo", {"disciplina": "panificazione", "diagnosi": [
        {"sintomo": "impasto assorbe troppo olio", "causa": "temperatura dell'olio troppo bassa",
         "correzione": "aumentare la temperatura dell'olio"}]}),
    ("Spaghetti aglio olio e bottarga", {"disciplina": "cucina", "diagnosi": [
        {"sintomo": "sapore troppo pungente e dominante", "causa": "uso eccessivo di aglio",
         "correzione": "ridurre la quantità di aglio a 3-4 spicchi"}]}),
    ("Pane Toscano all'Olio", {"disciplina": "panificazione", "diagnosi": [
        {"sintomo": "lievitazione insufficiente", "causa": "temperatura dell'acqua troppo bassa",
         "correzione": "aumentare leggermente la temperatura dell'acqua"}]}),
    ("Crema inglese al caffè", {"disciplina": "trasversale", "diagnosi": [
        {"sintomo": "crema grumosa", "causa": "temperatura superiore a 85°C",
         "correzione": "ridurre la temperatura e mescolare continuamente"}]}),
    ("Salsa Olandese", {"disciplina": "cucina", "diagnosi": []}),
]

FRASE_GIRO = "la mia maionese impazzisce: si separa e diventa liquida mentre aggiungo l'olio"


def _cause(sintomo, disciplina=""):
    return [c["causa"] for c in _cause_dal_patrimonio(sintomo, disciplina, PROTOCOLLI)]


def test_punteggiatura_tolta():
    assert _parole_sintomo("impazzisce: l'olio") == {"impazzisce", "olio"}
    assert _parole_sintomo("maionese, impazzita!") == {"maionese", "impazzita"}


def test_verbo_generico_non_ancora():
    # «separa» da solo non deve più agganciare «la caseina non si separa»
    assert _rilevanza_patrimonio({"separa"}, "la caseina non si separa") == 0
    assert _rilevanza_patrimonio(_parole_sintomo("si separa e diventa liquida mentre aggiungo"),
                                 "la caseina non si separa") == 0


def test_frase_del_giro_niente_vino_niente_altre_discipline():
    cause = _cause(FRASE_GIRO, "cucina")
    assert "pH troppo alto" not in cause
    assert "temperatura troppo alta" not in cause            # Sacher (pasticceria)
    assert "uso eccessivo di aglio" not in cause             # olio nel nome, non è una maionese
    assert "temperatura dell'olio troppo bassa" not in cause  # gnocco fritto all'olio


def test_frase_del_giro_porta_la_causa_comune():
    # «Maionese classica emulsionata» ha la diagnosi giusta, ma il suo sintomo («emulsione rotta»)
    # non condivide parole con la frase: entra perché il NOME del protocollo conta.
    cause = _cause(FRASE_GIRO, "cucina")
    assert "olio aggiunto troppo velocemente" in cause
    assert "ingredienti troppo freddi" in cause
    assert len(cause) == 3


def test_maionese_breve_e_senza_disciplina():
    for d in ("", "cucina"):
        cause = _cause("la mia maionese impazzisce", d)
        assert "olio aggiunto troppo velocemente" in cause
        assert "pH troppo alto" not in cause


def test_frase_senza_maionese_niente_vino():
    # stessa frase senza la parola «maionese»: le parole generiche da sole non tirano il vino
    assert "pH troppo alto" not in _cause("si separa e diventa liquida mentre aggiungo l'olio", "cucina")


def test_filtro_disciplina_tiene_trasversale():
    cause = _cause("la crema è grumosa", "pasticceria")
    assert cause == ["temperatura superiore a 85°C"]  # «trasversale» passa il filtro


def test_altra_disciplina_esclusa():
    # disciplina bar: il sintomo del vino non entra nemmeno se le parole coincidono
    assert _cause("la caseina non si separa", "bar") == []
    # nella sua disciplina, invece, resta
    assert _cause("la caseina non si separa", "vino") == ["pH troppo alto"]


def test_nome_combacia_pesa_meno_del_sintomo():
    out = _cause_dal_patrimonio("maionese rotta", "cucina", PROTOCOLLI)
    assert out[0]["da_protocollo"] == "Maionese al curry"     # sintomo + nome
    assert out[-1]["da_protocollo"] != "Maionese al curry"


def test_protocollo_senza_diagnosi_non_fa_da_ancora():
    # «olandese» nomina solo un protocollo SENZA diagnosi: non deve svuotare le altre piste
    assert "temperatura dell'olio superiore a 60°C" in _cause("il baccalà olandese separato", "cucina")


def test_segnaposto_sensori_scartato():
    s = [{"sensore": "vista/tatto/olfatto", "domanda": "cosa osservare"},
         {"sensore": "vista", "domanda": "cosa osservare"},
         {"sensore": "vista", "domanda": ""},
         {"sensore": "vista", "domanda": "l'olio resta in superficie in gocce?"}]
    assert _togli_segnaposto_sensori(s) == [{"sensore": "vista", "domanda": "l'olio resta in superficie in gocce?"}]
    assert _togli_segnaposto_sensori(None) == []
