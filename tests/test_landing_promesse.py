"""Promesse commerciali (criterio C5, decisione di Michele 22/12): finché non esistono la società,
gli abbonamenti e la prova gratuita, la landing e l'aiuto non promettono un prezzo né «7 giorni gratis».
Il pulsante principale dice ciò che è vero oggi: «Crea un account gratuito»."""
import re

from js_funzioni import leggi

FILE = ["templates/landing.html", "templates/help.html"]
VIETATE = [r"19[,.]99", r"7 giorni", r"7 days", r"7 días", r"7-day", r"prova 7", r"Atlante", r"Atlas\b"]


def test_niente_prezzo_ne_prova_gratuita_nelle_pagine_pubbliche():
    for f in FILE:
        t = leggi(f)
        for v in VIETATE:
            if f.endswith("help.html") and v in (r"Atlante", r"Atlas\b"):
                continue       # l'aiuto non è nel perimetro di questa correzione per l'Atlante
            assert not re.search(v, t), f"{f}: trovato «{v}»"


def test_pulsanti_principali_dicono_account_gratuito_in_tre_lingue():
    t = leggi("templates/landing.html")
    assert t.count('data-i18n="cta1">Crea un account gratuito<') == 1
    assert t.count('data-i18n="pr_pro_btn">Crea un account gratuito<') == 1
    for k in ("cta1", "pr_pro_btn"):
        riga = re.search(k + r":\s*\{it:\"([^\"]+)\", en:\"([^\"]+)\", es:\"([^\"]+)\"\}", t)
        assert riga and riga.groups() == ("Crea un account gratuito", "Create a free account", "Crea una cuenta gratuita"), k
    assert re.search(r'h_cta:\s*\{it:"Entra", en:"Sign in", es:"Entrar"\}', t)
