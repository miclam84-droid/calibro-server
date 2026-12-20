"""Quarantena delle ricette segnalate (revisore 20/12, punto A1).

Le ricette elencate in data/ricette_quarantena.json non vengono restituite da nessun canale
pubblico: lista, ricettario, ricerca, chat, card, pagine della singola ricetta, Vetrina del team.
Nascosta NON vuol dire corretta: la lista viene dal registro delle ricette con errori.
Le ricette che non sono in lista NON sono per questo certificate.

FAIL-CLOSED: la lista si legge all'import del modulo, e app.py importa questo modulo all'avvio.
Se il file manca, non si legge, o contiene un id non valido, l'import solleva un'eccezione e
l'app NON parte. Un'app che non parte non può mostrare per errore le ricette segnalate; su
Railway il deploy fallisce e resta in servizio la versione precedente. Non esiste nessun
percorso "lista vuota per default".

Rientro di una ricetta: PR che toglie l'id dal file, solo dopo correzione e verifica.
Nessuna scrittura nel database.
"""
import json
import re
from pathlib import Path

FILE_QUARANTENA = Path(__file__).resolve().parent / "data" / "ricette_quarantena.json"

_ID_VALIDO = re.compile(r"[a-z0-9][a-z0-9._-]*")
_COLONNA_VALIDA = re.compile(r"[a-z_][a-z0-9_]*(\.[a-z_][a-z0-9_]*)?")


class QuarantenaNonDisponibile(RuntimeError):
    """La lista di quarantena non è leggibile: l'app non deve partire."""


def carica_documento(percorso=FILE_QUARANTENA):
    """Legge e valida la lista UNA volta. Restituisce (ids, nomi): due frozenset, gli id e i nomi
    (minuscoli, senza spazi ai bordi) delle ricette in quarantena. Solleva QuarantenaNonDisponibile
    per qualunque problema: file assente, JSON rotto, struttura inattesa, id non valido, nome non
    stringa. Gli id e i nomi vengono dallo stesso documento letto una sola volta."""
    try:
        doc = json.loads(Path(percorso).read_text(encoding="utf-8"))
    except Exception as e:  # file assente, permessi, JSON rotto
        raise QuarantenaNonDisponibile(f"lista quarantena non leggibile: {percorso}: {e}") from e
    voci = doc.get("ids") if isinstance(doc, dict) else None
    if not isinstance(voci, list):
        raise QuarantenaNonDisponibile("lista quarantena senza la chiave 'ids' (lista)")
    ids, nomi = set(), set()
    for v in voci:
        rid = v.get("id") if isinstance(v, dict) else None
        if not isinstance(rid, str) or not _ID_VALIDO.fullmatch(rid):
            raise QuarantenaNonDisponibile(f"id non valido nella lista quarantena: {rid!r}")
        nome = v.get("nome", "")
        if nome is None:
            nome = ""
        if not isinstance(nome, str):
            raise QuarantenaNonDisponibile(f"nome non valido nella lista quarantena per {rid}: {nome!r}")
        ids.add(rid)
        if nome.strip():
            nomi.add(nome.strip().lower())
    return frozenset(ids), frozenset(nomi)


def carica(percorso=FILE_QUARANTENA):
    """Solo gli id (stessa lettura e stessa validazione di carica_documento)."""
    return carica_documento(percorso)[0]


# Caricata una volta, all'import (fail-closed: se fallisce, l'import fallisce).
_IDS, _NOMI = carica_documento()


def ids_in_quarantena():
    return _IDS


def nomi_in_quarantena():
    """Nomi normalizzati (minuscoli, senza spazi ai bordi) delle ricette in quarantena."""
    return _NOMI


def ricetta_visibile(rid):
    """True se la ricetta può essere mostrata. Un id vuoto o non stringa non è in quarantena
    (non esiste come ricetta canonica)."""
    return not (isinstance(rid, str) and rid in _IDS)


def nome_in_quarantena(nome):
    """True se il nome coincide (senza maiuscole) con quello di una ricetta in quarantena."""
    return isinstance(nome, str) and nome.strip().lower() in _NOMI


def filtra_ricette(righe, chiave="id"):
    """Toglie da una lista di dict (o righe con chiave) le ricette in quarantena."""
    out = []
    for r in righe:
        try:
            rid = r[chiave]
        except Exception:
            rid = None
        if ricetta_visibile(rid):
            out.append(r)
    return out


def sql_escludi(colonna="id"):
    """Frammento SQL che esclude le ricette in quarantena, da mettere in AND nella WHERE.
    Gli id sono validati all'avvio ([a-z0-9._-]), quindi i letterali sono sicuri; niente
    parametri, così funziona uguale con %s (psycopg2) e ? (sqlite) e non sposta i parametri
    delle query esistenti. Nessun '%' nei letterali (gli id non lo possono contenere)."""
    if not _COLONNA_VALIDA.fullmatch(colonna or ""):
        raise ValueError(f"colonna non valida: {colonna!r}")
    if not _IDS:
        return "1=1"
    lits = ",".join("'" + i + "'" for i in sorted(_IDS))
    return f"{colonna} NOT IN ({lits})"
