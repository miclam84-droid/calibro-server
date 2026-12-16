"""S15 · G04 · G04-d · G01 (revisore 15/12/2026): i seed restano allineati ai contenimenti eseguiti su Postgres-Wh3S.
Impedisce di reintrodurre, dai sorgenti, le affermazioni microbiologiche sospese.
Nota: i seed NON si applicano alla produzione (migrate_postgres.py fa TRUNCATE: vedi voce R-MIGRATE)."""
import glob
import pytest

CARTELLE = ("grafo", "grafo_fix")


def _leggi(percorso):
    with open(percorso, encoding="utf-8") as f:
        return f.read()


def _tutti_i_seed():
    return [p for c in CARTELLE for p in sorted(glob.glob(f"{c}/*.sql"))]


# Frasi tolte dal database il 15/12: non devono ricomparire in nessun seed.
FRASI_SOSPESE = [
    # S15
    "Erbe fresche in aceto: 7-14 giorni a T ambiente",
    "sicuro quando pH sotto 4,6",
    # G04 / G04-d (la tecnica non ha seed: la guardia vale per tutti i file)
    "per prevenire la proliferazione batterica",
    "to prevent bacterial proliferation",
    "para prevenir la proliferación bacteriana",
    "compromettendo la sicurezza alimentare",
    "agire principalmente come antimicrobico e conservante",
    "act primarily as an antimicrobial and preservative",
    "actúe principalmente como antimicrobiano y conservante",
    "grazie all''azione antimicrobica del fumo",
    "grazie all'azione antimicrobica del fumo",
    "creando una barriera per microrganismi",
    "creating a barrier for microorganisms",
    "creando una barrera para microorganismos",
    # G01
    "0 UFC/g per L. monocytogenes",
    "<100 UFC/g E. coli in prodotti cotti",
]


@pytest.mark.parametrize("frase", FRASI_SOSPESE)
def test_nessun_seed_reintroduce_frasi_sospese(frase):
    trovati = [p for p in _tutti_i_seed() if frase in _leggi(p)]
    assert trovati == [], f"«{frase}» ricompare in {trovati}"


def test_s15a_nessun_collegamento_infusione_verso_fermentato_lattico():
    testo = _leggi("grafo/seed-fenomeno-infusione.sql")
    assert "'fen-infusione', 'prod-fermentato-lacto'" not in testo
    # il resto del seed resta: botaniche in alcol
    assert "Botaniche in alcol 65-70%: 2-4 settimane" in testo


@pytest.mark.parametrize("cartella", CARTELLE)
def test_s15b_nota_del_fermentato_vuota(cartella):
    testo = _leggi(f"{cartella}/seed-agganci-sicurezza.sql")
    assert "('prod-fermentato-lacto', 'Prodotto', 'Fermentato lattico (salamoia)', 'sicurezza',\n '{\"nota\":\"\"}')" in testo
    # le altre note restano invariate
    assert "shelf life orientativa 24-72h a 4C" in testo and "shelf life max 24h a 4C" in testo


@pytest.mark.parametrize("cartella", CARTELLE)
def test_g01_numero_bersaglio_contaminazione_vuoto(cartella):
    testo = _leggi(f"{cartella}/seed-sicurezza-contaminazione.sql")
    assert '"numero_bersaglio":""' in testo
    assert "monocytogenes" not in testo


@pytest.mark.parametrize("nome", ["seed-agganci-sicurezza.sql", "seed-sicurezza-contaminazione.sql"])
def test_grafo_e_grafo_fix_identici(nome):
    assert _leggi(f"grafo/{nome}") == _leggi(f"grafo_fix/{nome}")


def test_s15b_collegamento_fermentazione_lattica_senza_garanzia_di_sicurezza():
    """PR separata (revisore 15/12): solo il frammento del collegamento, NON il target del nodo (voce S15-c)."""
    testo = _leggi("grafo/seed-fenomeno-fermentazione-lattica.sql")
    assert "pH <4,6 per sicurezza" not in testo
    assert '''('fen-fermentazione-lattica', 'prod-fermentato-lacto', 'si_manifesta_in',
 '{"target":"3,2-3,8 pH finale kimchi/crauti","causa":"I lattobacilli producono acido lattico finché il pH non è troppo basso per la loro stessa sopravvivenza — l acidità diventa il proprio conservante"}')''' in testo
    # il target del nodo fen-fermentazione-lattica è la voce S15-c: decisione separata, non toccato qui


def test_s_olio_nessun_seed_reintroduce_le_erbe_in_olio_a_caldo_sicuro():
    """S-OLIO (revisore 16/12): bonifica preventiva della sorgente. Scaldare erbe in olio a 60-70 °C non è una
    misura validata contro C. botulinum. La riga non era nel database."""
    for p in _tutti_i_seed():
        testo = _leggi(p)
        assert "metodo a caldo sicuro" not in testo, p
        assert "Erbe in olio: 60-70°C" not in testo, p
    # resta il collegamento verso prod-bitter già presente nel database (botaniche in alcol)
    testo = _leggi("grafo/seed-fenomeno-infusione.sql")
    assert "Botaniche in alcol 65-70%: 2-4 settimane a T ambiente al riparo dalla luce" in testo
