"""Testi visibili all'utente (revisore 19/12).
a) Modulo di contatto di /help: nessuna promessa di risposta. Il modulo non invia il token
   dell'account, quindi per il server il messaggio è sempre anonimo: niente «ti rispondo».
b) I composti aromatici in comune descrivono una somiglianza chimica, non provano che un
   abbinamento sia gradevole: via le frasi che li presentano come la causa."""
from js_funzioni import esegui, estrai_funzione, leggi

HELP = leggi("templates/help.html")
LAB = leggi("templates/lab-esperimento.html")   # il vecchio laboratorio.html è stato unificato qui (22/12)
HOME = leggi("templates/home-nuova.html")


# ---------- a) modulo di contatto in help.html ----------

PROMESSE = [
    "ti rispondo direttamente", "I'll reply directly", "te respondo directamente",
    "Ti rispondo presto", "I'll reply soon", "Te respondo pronto",
]


def test_help_nessuna_promessa_di_risposta():
    trovate = [p for p in PROMESSE if p in HELP]
    assert trovate == []


def test_help_modulo_spiega_che_non_abbiamo_l_email():
    assert "Da questa pagina non riceviamo il tuo indirizzo email" in HELP          # HTML + it
    assert HELP.count("Da questa pagina non riceviamo il tuo indirizzo email") == 2
    assert "From this page we don't receive your email address" in HELP
    assert "Desde esta página no recibimos tu dirección de email" in HELP


_HELP_CORPO = """
document.getElementById('support-text').value = 'aiuto';
await inviaRichiestaSupporto();
esito({reply: document.getElementById('support-reply').textContent});
"""


def test_help_200_senza_risposta_del_server_non_promette_nulla():
    js = estrai_funzione(HELP, "async function inviaRichiestaSupporto(")
    e = esegui(js, _HELP_CORPO, {"status": 200, "corpo": {}})
    assert e["reply"] == "Messaggio ricevuto."


# ---------- b) composti in comune = somiglianza chimica, non prova ----------

CAUSA = [
    # help.html a1 (HTML + dizionario)
    "il motivo, non un'opinione", "il motivo, non un\\'opinione",
    "the reason, not an opinion", "el motivo, no una opinión",
    # vecchio footer di laboratorio.html (HTML + dizionario): non deve tornare nella pagina unica
    "nasce dai composti in comune", "comes from the compounds in common",
    "nace de los compuestos en común",
    # home-nuova.html d_analizza
    "perché un abbinamento funziona", "why a pairing works", "por qué funciona una combinación",
]


def test_nessuna_frase_che_presenta_i_composti_come_causa():
    trovate = [p for p in CAUSA if p in HELP or p in LAB or p in HOME]
    assert trovate == []


def test_help_a1_somiglianza_chimica_it_en_es():
    assert HELP.count("una somiglianza chimica, non la prova che l'abbinamento sia buono") == 1   # HTML
    assert HELP.count("una somiglianza chimica, non la prova che l\\'abbinamento sia buono") == 1  # dizionario
    assert "a chemical similarity, not proof that the pairing is good" in HELP
    assert "una similitud química, no la prueba de que la combinación sea buena" in HELP


def test_laboratorio_footer_testo_approvato_it_en_es():
    it = ("La condivisione di composti aromatici descrive una somiglianza chimica tra ingredienti. "
          "Non dimostra, da sola, che il loro abbinamento sia gradevole o gastronomicamente riuscito.")
    assert LAB.count(it) == 1   # 22/12: dizionario del confronto nella pagina unica /lab (prima HTML + dizionario)
    assert ("Sharing aroma compounds describes a chemical similarity between ingredients. It does not "
            "prove, on its own, that their pairing is pleasant or gastronomically successful.") in LAB
    assert ("Compartir compuestos aromáticos describe una similitud química entre ingredientes. No "
            "demuestra, por sí solo, que su combinación sea agradable o gastronómicamente acertada.") in LAB


def test_home_analizza_descrizione_neutra():
    assert ('d_analizza: {it:"cosa hanno in comune due ingredienti", en:"what two ingredients have '
            'in common", es:"qué tienen en común dos ingredientes"}') in HOME
