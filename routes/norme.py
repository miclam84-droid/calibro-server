# -*- coding: utf-8 -*-
# NORME — prima versione della pagina «Norme» (pilastro HACCP), IT/EN/ES.
#
# Sola lettura: la pagina legge il file statico data/normativa/normativa.json (130 voci: Italia,
# UE, Spagna, Regno Unito, Irlanda, USA, raccolta del 27/12/2026). Niente database, niente AI,
# niente dati dell'utente, niente segreti. Una sola rotta GET pubblica: /norme.
#
# ONESTÀ (regole HACCP-3/4, CONT-23, UI-1):
#  - la pagina mostra solo ciò che c'è nei dati: titolo, atto, data, sintesi, obbligo, vigenza,
#    link alla fonte e stato di verifica; nessuna frase nuova che affermi obblighi;
#  - le sintesi esistono in italiano (sempre) e nella lingua locale per gli atti esteri;
#    l'inglese e lo spagnolo non si scrivono dove la colonna non è compilata: si mostra
#    l'italiano con la nota «disponibile solo in italiano»;
#  - in testa: informazione di orientamento, non consulenza legale; la regola vigente va
#    verificata con l'autorità competente (ASL/SIAN in Italia); data della raccolta.
#
# ORDINANZE SCADUTE: si mostrano, ma separate in fondo e marcate «scaduta il …», mai nell'elenco
# delle norme in vigore. Motivo: sono la prova che quel divieto torna (l'Emilia-Romagna rinnova
# ogni anno la sua; Rimini e Ostellato sono esempi comunali) e nasconderle toglierebbe
# all'utente l'informazione di orientamento; mostrarle tra le altre invece le farebbe sembrare
# vigenti. La scadenza si confronta con la data di oggi (Europe/Rome) a ogni richiesta.
#
# VIGENZA (revisione interna PR #868): ogni voce ha `stato_vigenza` a lista chiusa. Abrogate e
# proposte (disegno di legge) vanno nella sezione separata «Abrogate o non in vigore», con l'atto
# che le ha abrogate e senza badge di obbligo. Vigenza controversa, da verificare o possibile revoca
# non verificata: restano nell'elenco ma con un badge di avviso, il badge di obbligo neutro (mai
# verde) e il testo della vigenza visibile. I regolamenti UE compaiono anche per Spagna e Irlanda.
#
# SCHEDA DELL'ATTO (revisore esterno 27/12 sera): per ogni voce destinatari, giurisdizione,
# pubblicazione, entrata in vigore, scadenza (solo dove prevista), modifiche, sostituzioni e
# abrogazioni. I valori vengono solo dai documenti di ricerca: dove mancano la pagina scrive
# «non indicato», mai un valore dedotto. Le ordinanze mostrano sempre, fuori dal riquadro chiuso,
# a chi, dove e quando si applicano. Gli esiti negativi della ricerca usano la formula NT
# («nessuna disposizione specifica individuata…»), che non afferma l'assenza della norma.
#
# FILTRI lato server (parametri GET paese, area, tema, lang): la pagina funziona anche senza
# JavaScript. Paese predefinito: italiano -> Italia + UE; spagnolo -> Spagna; inglese -> nessuno,
# la pagina chiede di scegliere. Valori sconosciuti dei parametri: ignorati, mai ripetuti.
import datetime
import json
import os
import re
from functools import lru_cache
from zoneinfo import ZoneInfo

from flask import Blueprint, make_response, render_template, request

bp_norme = Blueprint("norme", __name__)

RADICE = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
FILE_DATI = os.path.join(RADICE, "data", "normativa", "normativa.json")

LINGUE = ("it", "en", "es")
PAESI = ("IT", "UE", "ES", "GB", "IE", "US")          # «IT» nel filtro = Italia + UE
OBBLIGHI = ("LEGGE", "LINEA GUIDA UFFICIALE", "BUONA PRATICA", "ORDINANZA TEMPORANEA")
STATI = ("VERIFICATO", "VERIFICATO_COPIA_NON_UFFICIALE", "SOLO_FONTE_SECONDARIA")
AMBITI = ("UE", "federale", "nazionale", "statale", "regionale", "comunale")
TEMI = ("allergeni", "uova", "pesce", "temperature", "formazione", "registrazione",
        "rintracciabilità", "MOCA", "acqua", "sanzioni", "altro")
VIGENZE = ("in_vigore", "vigenza_da_verificare", "vigenza_controversa", "revoca_non_verificata",
           "scaduta", "abrogato", "proposta")
NON_IN_VIGORE = ("abrogato", "proposta")                 # sezione separata «Abrogate o non in vigore»
PAESI_UE = ("IT", "ES", "IE")                            # dove si mostrano anche i regolamenti UE
SOLO_NAZIONALI = "_nazionali"
PAESE_PREDEFINITO = {"it": "IT", "es": "ES", "en": None}


def oggi():
    """Data di oggi a Roma (i test la sostituiscono)."""
    return datetime.datetime.now(ZoneInfo("Europe/Rome")).date()


# ── etichette dell'interfaccia (sistema di traduzione del nuovo frontend: I18N_DICT) ──────────
T = {
    "titolo_pagina": {"it": "Norme — Matter Bench", "en": "Food safety rules — Matter Bench",
                      "es": "Normativa — Matter Bench"},
    "eyebrow": {"it": "HACCP", "en": "HACCP", "es": "APPCC"},
    "h1": {"it": "Norme", "en": "Rules and guidance", "es": "Normativa"},
    "lead": {"it": "Una raccolta, non completa, di norme di igiene e sicurezza alimentare che toccano un locale: "
                   "leggi, linee guida ufficiali e ordinanze, ognuna con il link alla fonte e con lo stato della "
                   "verifica. I limiti della raccolta sono in fondo alla pagina.",
             "en": "A collection, not complete, of food hygiene and safety rules that affect a food business: "
                   "laws, official guidance and orders, each with a link to its source and its verification "
                   "status. The limits of the collection are at the bottom of the page.",
             "es": "Una recopilación, no completa, de normas de higiene y seguridad alimentaria que afectan a un "
                   "local: leyes, guías oficiales y órdenes, cada una con el enlace a la fuente y el estado de la "
                   "verificación. Los límites de la recopilación están al final de la página."},
    "avviso_t": {"it": "Informazione di orientamento, non consulenza legale.",
                 "en": "Guidance only, not legal advice.",
                 "es": "Información orientativa, no asesoramiento jurídico."},
    "avviso": {"it": "Le sintesi possono essere incomplete e le norme cambiano. La regola vigente va "
                     "verificata con l'autorità competente: in Italia l'ASL (servizio SIAN).",
               "en": "Summaries may be incomplete and rules change. Always check the rule in force with "
                     "the competent authority (in Italy, the local health authority ASL – SIAN service).",
               "es": "Los resúmenes pueden estar incompletos y las normas cambian. La norma vigente debe "
                     "comprobarse con la autoridad competente (en Italia, la ASL – servicio SIAN)."},
    "aggiornato": {"it": "Raccolta aggiornata al", "en": "Collection last updated", "es": "Recopilación actualizada el"},
    "f_paese": {"it": "Paese", "en": "Country", "es": "País"},
    "f_area": {"it": "Regione o area", "en": "Region or area", "es": "Región o área"},
    "f_tema": {"it": "Tema", "en": "Topic", "es": "Tema"},
    "f_scegli": {"it": "Scegli…", "en": "Choose…", "es": "Elige…"},
    "f_tutte": {"it": "Tutte", "en": "All", "es": "Todas"},
    "f_tutti": {"it": "Tutti", "en": "All", "es": "Todos"},
    "f_nazionali": {"it": "Solo norme nazionali", "en": "National rules only", "es": "Solo normas nacionales"},
    "f_applica": {"it": "Applica", "en": "Apply", "es": "Aplicar"},
    "f_nota_area": {"it": "Scegliendo una regione vedi anche le norme nazionali (e quelle UE).",
                    "en": "Choosing a region also shows the national rules (and EU rules).",
                    "es": "Al elegir una región ves también las normas nacionales (y las de la UE)."},
    "scegli_paese": {"it": "Scegli un paese per vedere le norme.", "en": "Choose a country to see its rules.",
                     "es": "Elige un país para ver sus normas."},
    "conta_1": {"it": "norma mostrata", "en": "rule shown", "es": "norma mostrada"},
    "conta_n": {"it": "norme mostrate", "en": "rules shown", "es": "normas mostradas"},
    "nessuna": {"it": "Nessuna norma con questi filtri.", "en": "No rules match these filters.",
                "es": "Ninguna norma con estos filtros."},
    "fonte": {"it": "Fonte", "en": "Source", "es": "Fuente"},
    "articoli": {"it": "Articoli", "en": "Articles", "es": "Artículos"},
    "vigenza": {"it": "Vigenza", "en": "Status in force", "es": "Vigencia"},
    "nota_verifica": {"it": "Nota sulla verifica", "en": "Verification note", "es": "Nota sobre la verificación"},
    "solo_it": {"it": "Sintesi disponibile solo in italiano.", "en": "Summary available in Italian only.",
                "es": "Resumen disponible solo en italiano."},
    "nota_in_it": {"it": "", "en": "(in Italian)", "es": "(en italiano)"},
    "altra_lingua_en": {"it": "Sintesi in inglese", "en": "Summary in English", "es": "Resumen en inglés"},
    "altra_lingua_es": {"it": "Sintesi in spagnolo", "en": "Summary in Spanish", "es": "Resumen en español"},
    "altra_lingua_it": {"it": "Sintesi in italiano", "en": "Summary in Italian", "es": "Resumen en italiano"},
    "scadute_t": {"it": "Ordinanze scadute", "en": "Expired orders", "es": "Órdenes caducadas"},
    "scadute_d": {"it": "Non sono più in vigore. Restano qui come esempio: ordinanze simili possono tornare, "
                        "controlla con l'autorità competente.",
                  "en": "No longer in force. Kept here as examples: similar orders may be issued again, "
                        "check with the competent authority.",
                  "es": "Ya no están en vigor. Se mantienen como ejemplo: pueden volver órdenes similares, "
                        "consúltalo con la autoridad competente."},
    "abrogate_t": {"it": "Abrogate o non in vigore", "en": "Repealed or not in force", "es": "Derogadas o no vigentes"},
    "abrogate_d": {"it": "Non valgono più (o non sono mai entrate in vigore): restano qui per riconoscerle se le trovi citate.",
                   "en": "No longer apply (or never came into force): kept here so you can recognise them if you see them cited.",
                   "es": "Ya no se aplican (o nunca entraron en vigor): se mantienen para reconocerlas si las ves citadas."},
    "titolo_it": {"it": "Titolo in italiano:", "en": "Italian title:", "es": "Título en italiano:"},
    "limiti_t": {"it": "Limiti di questa raccolta", "en": "Limits of this collection", "es": "Límites de esta recopilación"},
    # scheda dell'atto (revisore esterno 27/12 sera): destinatari, territorio, date, modifiche
    "scheda": {"it": "Scheda dell'atto", "en": "Act details", "es": "Ficha del acto"},
    "destinatari": {"it": "A chi si applica", "en": "Who it applies to", "es": "A quién se aplica"},
    "territorio": {"it": "Dove si applica", "en": "Where it applies", "es": "Dónde se aplica"},
    "pubblicazione": {"it": "Pubblicazione", "en": "Published", "es": "Publicación"},
    "entrata": {"it": "Entrata in vigore", "en": "In force from", "es": "Entrada en vigor"},
    "scadenza": {"it": "Scadenza", "en": "End date", "es": "Fin de vigencia"},
    "modificato_da": {"it": "Modificato da", "en": "Amended by", "es": "Modificado por"},
    "sostituito_da": {"it": "Sostituito da", "en": "Superseded by", "es": "Sustituido por"},
    "sostituisce": {"it": "Abroga, sostituisce o modifica", "en": "Repeals, replaces or amends",
                    "es": "Deroga, sustituye o modifica"},
    "pubblicazione_di": {"it": "data della {x}, che ha sostituito il testo", "en": "date of {x}, which replaced the text",
                         "es": "fecha de la {x}, que sustituyó el texto"},
    "abrogato_da": {"it": "Abrogato da", "en": "Repealed by", "es": "Derogado por"},
    "non_indicato": {"it": "non indicato", "en": "not stated", "es": "no indicado"},
}

# giurisdizione per la scheda (il filtro usa PAESE_NOME, dove «IT» vuol dire Italia + UE)
GIURISDIZIONE = {
    "IT": {"it": "Italia", "en": "Italy", "es": "Italia"},
    "UE": {"it": "Unione europea", "en": "European Union", "es": "Unión Europea"},
    "ES": {"it": "Spagna", "en": "Spain", "es": "España"},
    "GB": {"it": "Regno Unito", "en": "United Kingdom", "es": "Reino Unido"},
    "IE": {"it": "Irlanda", "en": "Ireland", "es": "Irlanda"},
    "US": {"it": "Stati Uniti", "en": "United States", "es": "Estados Unidos"},
}
DAL = {"it": "dal {d}", "en": "from {d}", "es": "desde {d}"}

PAESE_NOME = {
    "IT": {"it": "Italia + UE", "en": "Italy + EU", "es": "Italia + UE"},
    "UE": {"it": "Solo UE", "en": "EU only", "es": "Solo UE"},
    "ES": {"it": "Spagna", "en": "Spain", "es": "España"},
    "GB": {"it": "Regno Unito", "en": "United Kingdom", "es": "Reino Unido"},
    "IE": {"it": "Irlanda", "en": "Ireland", "es": "Irlanda"},
    "US": {"it": "Stati Uniti", "en": "United States", "es": "Estados Unidos"},
}
PAESE_SIGLA = {"IT": "IT", "UE": "UE", "ES": "ES", "GB": "UK", "IE": "IE", "US": "US"}

TEMA_NOME = {
    "allergeni": {"it": "Allergeni", "en": "Allergens", "es": "Alérgenos"},
    "uova": {"it": "Uova", "en": "Eggs", "es": "Huevos"},
    "pesce": {"it": "Pesce e frutti di mare", "en": "Fish and shellfish", "es": "Pescado y marisco"},
    "temperature": {"it": "Temperature", "en": "Temperatures", "es": "Temperaturas"},
    "formazione": {"it": "Formazione", "en": "Training", "es": "Formación"},
    "registrazione": {"it": "Registrazione", "en": "Registration", "es": "Registro"},
    "rintracciabilità": {"it": "Rintracciabilità", "en": "Traceability", "es": "Trazabilidad"},
    "MOCA": {"it": "Materiali a contatto (MOCA)", "en": "Food contact materials", "es": "Materiales en contacto"},
    "acqua": {"it": "Acqua", "en": "Water", "es": "Agua"},
    "sanzioni": {"it": "Sanzioni", "en": "Penalties", "es": "Sanciones"},
    "altro": {"it": "Igiene generale e altro", "en": "General hygiene and other", "es": "Higiene general y otros"},
}

AMBITO_NOME = {
    "UE": {"it": "UE", "en": "EU", "es": "UE"},
    "federale": {"it": "federale", "en": "federal", "es": "federal"},
    "nazionale": {"it": "nazionale", "en": "national", "es": "nacional"},
    "statale": {"it": "statale", "en": "state", "es": "estatal"},
    "regionale": {"it": "regionale", "en": "regional", "es": "regional"},
    "comunale": {"it": "comunale", "en": "municipal", "es": "municipal"},
}

OBBLIGO_NOME = {
    "LEGGE": {"it": "Legge", "en": "Law", "es": "Ley"},
    "LINEA GUIDA UFFICIALE": {"it": "Linea guida ufficiale", "en": "Official guidance", "es": "Guía oficial"},
    "BUONA PRATICA": {"it": "Buona pratica", "en": "Good practice", "es": "Buena práctica"},
    "ORDINANZA TEMPORANEA": {"it": "Ordinanza temporanea", "en": "Temporary order", "es": "Orden temporal"},
}
ORDINANZA_FINO = {"it": "Ordinanza temporanea (fino al {d})", "en": "Temporary order (until {d})",
                  "es": "Orden temporal (hasta el {d})"}
ORDINANZA_SENZA_DATA = {"it": "Ordinanza temporanea (scadenza non indicata)",
                        "en": "Temporary order (no end date stated)",
                        "es": "Orden temporal (sin fecha de fin indicada)"}
ORDINANZA_SCADUTA = {"it": "Ordinanza scaduta il {d}", "en": "Order expired on {d}", "es": "Orden caducada el {d}"}

VIGENZA_NOME = {
    "vigenza_controversa": {"it": "Vigenza controversa", "en": "Disputed whether still in force",
                            "es": "Vigencia controvertida"},
    "vigenza_da_verificare": {"it": "Vigenza da verificare", "en": "In-force status not verified",
                              "es": "Vigencia por verificar"},
    "revoca_non_verificata": {"it": "Possibile revoca non verificata", "en": "Possible revocation not checked",
                              "es": "Posible revocación no verificada"},
    "proposta": {"it": "Proposta di legge (iter non verificato)", "en": "Bill (progress not verified)",
                 "es": "Proyecto de ley (tramitación no verificada)"},
}
ABROGATA_DA = {"it": "Abrogata da {x}", "en": "Repealed by {x}", "es": "Derogada por {x}"}
ABROGATA_DA_DAL = {"it": "Abrogata da {x} (dal {d})", "en": "Repealed by {x} (from {d})", "es": "Derogada por {x} (desde {d})"}

STATO_NOME = {
    "VERIFICATO": {"it": "Verificato su fonte ufficiale", "en": "Verified on official source",
                   "es": "Verificado en fuente oficial"},
    "VERIFICATO_COPIA_NON_UFFICIALE": {"it": "Testo letto su copia non ufficiale",
                                       "en": "Text read on an unofficial copy",
                                       "es": "Texto leído en una copia no oficial"},
    "SOLO_FONTE_SECONDARIA": {"it": "Solo fonte secondaria", "en": "Secondary source only",
                              "es": "Solo fuente secundaria"},
}

# «NON TROVATO» (revisore esterno 27/12 sera): un esito negativo della ricerca non prova che la norma
# non esista. Ogni limite di questo tipo usa la stessa formula, nelle tre lingue.
NT = {"it": "nessuna disposizione specifica individuata nella ricerca effettuata (27/12/2026); verifica da completare",
      "en": "nothing specific identified in the search carried out (27/12/2026); verification still to be completed",
      "es": "ninguna disposición específica identificada en la búsqueda realizada (27/12/2026); verificación pendiente de completar"}


def _nt(oggetto, dopo=None):
    """«oggetto: <formula NT>. dopo» nelle tre lingue (oggetto e dopo: dizionari it/en/es)."""
    return {l: oggetto[l] + ": " + NT[l] + "." + ((" " + dopo[l]) if dopo else "") for l in LINGUE}


# Limiti dichiarati nei due documenti di ricerca del 27/12 (NORMATIVA-*-27-12.md, «Limiti» e §7).
LIMITI = {
    "IT": {"it": "Alcune Regioni sono note solo da fonti secondarie: lo dice il badge di ogni voce.",
           "en": "Some Italian regions are known only from secondary sources: each entry's badge says so.",
           "es": "Algunas regiones italianas solo se conocen por fuentes secundarias: lo indica la etiqueta de cada norma."},
    "UE": {"it": "I regolamenti UE valgono direttamente in tutti i paesi dell'Unione: per Italia, Spagna e Irlanda sono inclusi nell'elenco.",
           "en": "EU regulations apply directly in every EU country: for Italy, Spain and Ireland they are included in the list.",
           "es": "Los reglamentos de la UE se aplican directamente en todos los países de la Unión: para Italia, España e Irlanda están incluidos en la lista."},
    "ES": {"it": "Lette solo 3 Comunità autonome su 17 (Castilla y León, Baleari, Andalusia); le altre 14 e le "
                 "loro leggi sulle sanzioni non sono state verificate.",
           "en": "Only 3 of 17 autonomous communities were read (Castilla y León, Balearic Islands, Andalusia); "
                 "the other 14 and their penalty laws were not checked.",
           "es": "Solo se han leído 3 de 17 comunidades autónomas (Castilla y León, Illes Balears, Andalucía); "
                 "las otras 14 y sus leyes sancionadoras no se han verificado."},
    "GB": _nt({"it": "Galles e Irlanda del Nord, atti di recepimento della regola PPDS (Natasha's Law)",
               "en": "Wales and Northern Ireland, instruments implementing the PPDS rules (Natasha's Law)",
               "es": "Gales e Irlanda del Norte, actos de aplicación de la norma PPDS (Natasha's Law)"}),
    "IE": _nt({"it": "Irlanda, importi delle sanzioni negli atti letti",
               "en": "Ireland, penalty amounts in the acts that were read",
               "es": "Irlanda, importes de las sanciones en los actos leídos"}),
    "US": {"it": "Il Food Code della FDA è un modello: diventa legge solo dove uno Stato, una contea o una città "
                 "lo adotta. Verificati solo alcuni Stati (California, Massachusetts).",
           "en": "The FDA Food Code is a model: it becomes law only where a state, county or city adopts it. "
                 "Only some states were checked (California, Massachusetts).",
           "es": "El Food Code de la FDA es un modelo: solo es ley donde un estado, condado o ciudad lo adopta. "
                 "Solo se han comprobado algunos estados (California, Massachusetts)."},
}


# Esiti «NON TROVATO» della ricerca italiana del 27/12 (NORMATIVA-REGIONALE-COMPLETA-27-12.md §0, §2,
# §3, §4, §7 e «Siti che hanno bloccato la lettura»): limiti dichiarati, non affermazioni di assenza.
NON_TROVATI_IT = [
    _nt({"it": "Campania (Regione e ASL), obbligo per i ristoranti di usare solo uova pastorizzate",
         "en": "Campania (Region and local health authorities), requirement for restaurants to use only pasteurised eggs",
         "es": "Campania (Región y ASL), obligación para los restaurantes de usar solo huevo pasteurizado"},
        {"it": "Il bollettino regionale BURC non era consultabile in automatico; l'unico testo regionale individuato "
               "riguarda le mense scolastiche.",
         "en": "The regional bulletin BURC could not be searched automatically; the only regional text identified "
               "concerns school canteens.",
         "es": "El boletín regional BURC no se pudo consultar de forma automática; el único texto regional identificado "
               "se refiere a los comedores escolares."}),
    _nt({"it": "Altre Regioni, atto regionale vigente che imponga gli ovoprodotti nella ristorazione",
         "en": "Other regions, regional act in force requiring egg products in catering",
         "es": "Otras regiones, acto regional vigente que imponga ovoproductos en la restauración"},
        {"it": "Obblighi di questo tipo sono stati individuati solo in ordinanze temporanee.",
         "en": "Obligations of this kind were identified only in temporary orders.",
         "es": "Obligaciones de este tipo solo se han identificado en órdenes temporales."}),
    _nt({"it": "Pesce, atto di recepimento dell'Intesa 195/CSR/2015 in 18 Regioni e Province autonome",
         "en": "Fish, act implementing the 195/CSR/2015 agreement in 18 regions and autonomous provinces",
         "es": "Pescado, acto de aplicación del acuerdo 195/CSR/2015 en 18 regiones y provincias autónomas"},
        {"it": "Il testo delle linee guida non è stato letto.",
         "en": "The text of the guidelines was not read.",
         "es": "El texto de las directrices no se ha leído."}),
    _nt({"it": "Sardegna, atto vigente sulla formazione degli alimentaristi",
         "en": "Sardinia, act in force on food handler training",
         "es": "Cerdeña, acto vigente sobre la formación de manipuladores"}),
    _nt({"it": "Laboratori artigianali e gelaterie, atto regionale specifico vigente",
         "en": "Artisan workshops and ice-cream shops, specific regional act in force",
         "es": "Obradores artesanales y heladerías, acto regional específico vigente"}),
]
# Limite di accesso (non un esito «non trovato»): siti non leggibili in automatico quel giorno.
ACCESSO_IT = {"it": "Il 27/12 non è stato possibile leggere in automatico salute.gov.it, il BURC e il sito della Regione "
                    "Campania; gli atti UE non sono stati ricontrollati quel giorno.",
              "en": "On 27/12 salute.gov.it, the BURC and the Campania Region website could not be read automatically; "
                    "EU acts were not re-checked that day.",
              "es": "El 27/12 no se pudieron leer de forma automática salute.gov.it, el BURC ni la web de la Región de "
                    "Campania; los actos de la UE no se volvieron a comprobar ese día."}


def _l(d, lang):
    return d.get(lang) if d.get(lang) is not None else d["it"]


@lru_cache(maxsize=1)
def carica():
    with open(FILE_DATI, encoding="utf-8") as f:
        return json.load(f)


def _data_iso(s):
    try:
        return datetime.date.fromisoformat(s) if s and re.fullmatch(r"\d{4}-\d{2}-\d{2}", s) else None
    except ValueError:
        return None


def formato_data(s, lang):
    """2004-04-29 -> 29/04/2004 (it, es) o 2004-04-29 (en); anni e testi restano come sono."""
    d = _data_iso(s)
    if d is None:
        return s or ""
    return d.isoformat() if lang == "en" else d.strftime("%d/%m/%Y")


def regione(area):
    """«Campania - Comune di Napoli» -> «Campania»."""
    return area.split(" - ")[0].strip() if area else None


def scaduta(voce, giorno):
    if voce.get("stato_vigenza") == "scaduta":
        return True
    s = _data_iso(voce.get("scadenza"))
    return voce.get("obbligo") == "ORDINANZA TEMPORANEA" and s is not None and s < giorno


def badge_vigenza(voce, lang):
    """Badge di avviso sulla vigenza (None se in vigore o scaduta: la scadenza ha il suo badge)."""
    sv = voce.get("stato_vigenza")
    if sv == "abrogato":
        if voce.get("abrogato_dal"):
            return _l(ABROGATA_DA_DAL, lang).format(x=voce["abrogato_da"], d=formato_data(voce["abrogato_dal"], lang))
        return _l(ABROGATA_DA, lang).format(x=voce["abrogato_da"])
    if sv in VIGENZA_NOME:
        return _l(VIGENZA_NOME[sv], lang)
    return None


def badge_obbligo(voce, lang, giorno):
    if voce["obbligo"] != "ORDINANZA TEMPORANEA":
        return _l(OBBLIGO_NOME[voce["obbligo"]], lang)
    if not voce.get("scadenza"):
        return _l(ORDINANZA_SENZA_DATA, lang)
    d = formato_data(voce["scadenza"], lang)
    return _l(ORDINANZA_SCADUTA if scaduta(voce, giorno) else ORDINANZA_FINO, lang).format(d=d)


def del_paese(voci, paese):
    """Voci del paese; per i paesi UE anche i regolamenti UE (non per Regno Unito e USA)."""
    if paese in PAESI_UE:
        return [v for v in voci if v["paese"] in (paese, "UE")]
    return [v for v in voci if v["paese"] == paese]


def aree_del_paese(voci, paese):
    return sorted({regione(v["area"]) for v in del_paese(voci, paese) if v.get("area")}, key=str.casefold)


def temi_del_paese(voci, paese):
    presenti = {v["tema"] for v in del_paese(voci, paese)}
    return [t for t in TEMI if t in presenti]


def filtra(voci, paese, area, tema):
    out = del_paese(voci, paese)
    if area == SOLO_NAZIONALI:
        out = [v for v in out if not v.get("area")]
    elif area:
        out = [v for v in out if not v.get("area") or regione(v["area"]) == area]
    if tema:
        out = [v for v in out if v["tema"] == tema]
    return out


def sintesi_per(voce, lang):
    """(testo principale, lingua del testo, solo_italiano, [(lingua, testo) alternative])."""
    loc, loc_l = voce.get("sintesi_lingua_locale"), voce.get("lingua_locale")
    if loc and loc_l == lang:
        return loc, lang, False, [("it", voce["sintesi"])]
    altre = [(loc_l, loc)] if loc and loc_l else []
    return voce["sintesi"], "it", lang != "it", altre


def territorio(voce, lang):
    """«Italia — Emilia-Romagna - Comune di Rimini (comunale)»; per la UE solo «Unione europea»."""
    out = _l(GIURISDIZIONE[voce["paese"]], lang)
    if voce.get("area"):
        out += " — " + voce["area"]
    if voce["ambito"] != "UE":
        out += " (" + _l(AMBITO_NOME[voce["ambito"]], lang) + ")"
    return out


def atti_collegati(lista, lang):
    """[{atto, articoli?, dal}] -> ["D.Lgs 190/2006 (art. 2) (dal 29/05/2026)", …]; None se non indicato.
    «art.» è la stessa abbreviazione in italiano, inglese e spagnolo: nessun frammento da tradurre."""
    if not lista:
        return None
    return [a["atto"] + ((" (art. " + a["articoli"] + ")") if a.get("articoli") else "")
            + ((" (" + _l(DAL, lang).format(d=formato_data(a["dal"], lang)) + ")") if a.get("dal") else "")
            for a in lista]


def pubblicazione(voce, lang):
    """Data di pubblicazione; se è quella dell'atto che ha sostituito il testo, lo dice (D.Lgs 190/2006 art. 2)."""
    d = formato_data(voce.get("data_pubblicazione"), lang)
    if not d:
        return None
    if voce.get("pubblicazione_di"):
        d += " — " + T["pubblicazione_di"][lang].format(x=voce["pubblicazione_di"])
    return d


def scheda(voce, lang):
    """Campi della scheda dell'atto, nella lingua dell'interfaccia. None = «non indicato» nei dati di ricerca."""
    dest = voce.get("destinatari")
    return {
        "destinatari": _l(dest, lang) if dest else None,
        "territorio": territorio(voce, lang),
        "pubblicazione": pubblicazione(voce, lang),
        "entrata": formato_data(voce.get("entrata_in_vigore"), lang) or None,
        "scadenza": formato_data(voce.get("scadenza"), lang) or None,
        "mostra_scadenza": voce["obbligo"] == "ORDINANZA TEMPORANEA" or bool(voce.get("scadenza")),
        "modificato_da": atti_collegati(voce.get("modificato_da"), lang),
        "sostituito_da": atti_collegati(voce.get("sostituito_da"), lang),
        "sostituisce": atti_collegati(voce.get("sostituisce"), lang),
        "abrogato_da": atti_collegati([{"atto": voce["abrogato_da"], "dal": voce.get("abrogato_dal")}], lang)
                       if voce.get("abrogato_da") else None,
    }


def parametri(args):
    """Legge e valida i parametri GET. Valori sconosciuti -> ignorati (mai ripetuti nella pagina)."""
    voci = carica()["voci"]
    lang = args.get("lang", "")
    lang_esplicita = lang in LINGUE
    if not lang_esplicita:
        lang = "it"
    paese = args.get("paese", "")
    paese_esplicito = paese in PAESI
    if not paese_esplicito:
        paese = PAESE_PREDEFINITO[lang]
    area, tema = args.get("area", ""), args.get("tema", "")
    if not paese or (area != SOLO_NAZIONALI and area not in aree_del_paese(voci, paese)):
        area = ""
    if not paese or tema not in temi_del_paese(voci, paese):
        tema = ""
    return {"lang": lang, "lang_esplicita": lang_esplicita, "paese": paese,
            "paese_esplicito": paese_esplicito, "area": area, "tema": tema}


def contesto(args, giorno=None):
    giorno = giorno or oggi()
    dati = carica()
    voci = dati["voci"]
    p = parametri(args)
    lang, paese = p["lang"], p["paese"]
    attive, vecchie, abrogate = [], [], []
    if paese:
        for v in filtra(voci, paese, p["area"], p["tema"]):
            testo, testo_l, solo_it, altre = sintesi_per(v, lang)
            r = {
                "id": v["id"], "paese": v["paese"], "sigla": PAESE_SIGLA[v["paese"]],
                "area": v.get("area"), "ambito": _l(AMBITO_NOME[v["ambito"]], lang),
                "tema": _l(TEMA_NOME[v["tema"]], lang), "titolo": v["titolo"], "atto": v["atto"],
                "data": formato_data(v.get("data"), lang), "articoli": v.get("articoli"),
                "url": v["url"], "obbligo": v["obbligo"],
                "obbligo_badge": badge_obbligo(v, lang, giorno),
                "stato": v["stato_verifica"], "stato_badge": _l(STATO_NOME[v["stato_verifica"]], lang),
                "nota_verifica": v.get("nota_verifica"), "vigenza": v["vigenza"],
                "stato_vigenza": v.get("stato_vigenza", "in_vigore"),
                "vigenza_badge": badge_vigenza(v, lang),
                "vigenza_certa": v.get("stato_vigenza", "in_vigore") in ("in_vigore", "scaduta"),
                "sintesi": testo, "sintesi_lang": testo_l, "solo_it": solo_it,
                "altre": [{"lang": l2, "testo": t2, "etichetta": _l(T["altra_lingua_" + l2], lang)}
                          for l2, t2 in altre],
                "scaduta": scaduta(v, giorno),
                "ordinanza": v["obbligo"] == "ORDINANZA TEMPORANEA",
                "scheda": scheda(v, lang),
            }
            if r["stato_vigenza"] in NON_IN_VIGORE:
                abrogate.append(r)
            elif r["scaduta"]:
                vecchie.append(r)
            else:
                attive.append(r)
    opz_paesi = [{"v": k, "n": _l(PAESE_NOME[k], lang)} for k in PAESI]
    opz_aree = aree_del_paese(voci, paese) if paese else []
    opz_temi = [{"v": t, "n": _l(TEMA_NOME[t], lang)} for t in (temi_del_paese(voci, paese) if paese else [])]
    limiti = [_l(LIMITI[paese], lang)] if paese else []
    if paese == "IT":
        limiti += [_l(x, lang) for x in NON_TROVATI_IT] + [_l(ACCESSO_IT, lang)]
    if paese in PAESI_UE:
        limiti.append(_l(LIMITI["UE"], lang))
    return {
        "p": p, "lang": lang, "t": {k: _l(v, lang) for k, v in T.items()},
        "i18n": T, "attive": attive, "scadute": vecchie, "abrogate": abrogate,
        "aggiornato": formato_data(dati["aggiornato_il"], lang),
        "opz_paesi": opz_paesi, "opz_aree": opz_aree, "opz_temi": opz_temi, "limiti": limiti,
        "solo_nazionali": SOLO_NAZIONALI,
    }


@bp_norme.route("/norme", methods=["GET"])
def norme():
    """FRONTEND — Norme (HACCP): raccolta di norme e linee guida con fonte e stato di verifica.
    Sola lettura da file statico del repo: niente DB, niente AI, niente dati utente."""
    ctx = contesto(request.args)
    resp = make_response(render_template("norme.html", **ctx))
    resp.headers["Cache-Control"] = "no-cache, no-store, must-revalidate"
    resp.headers["Pragma"] = "no-cache"
    resp.headers["Expires"] = "0"
    return resp
