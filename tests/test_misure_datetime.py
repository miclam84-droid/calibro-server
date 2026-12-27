"""Riserva non bloccante del revisore 25/12 su #837 (misure del banco con consenso, già unita):
«confrontare i datetime direttamente invece dei float di timestamp() in _vince_account».

_vince_account decide, quando lo stesso fenomeno è sia sull'account sia sul telefono che si
sposta, quale stato resta: «misurato» batte «studiato», a parità vince il più recente.
1. il caso limite dove il float sbaglia ESISTE: dal 2243 due istanti a 1 µs danno lo stesso
   timestamp() (precisione del double) e il vecchio confronto dava la vittoria all'account
   anche se il telefono era più recente; il confronto fra datetime no;
2. equivalenza col comportamento di prima in tutti i casi normali (date di oggi, fusi orari
   diversi, assenza di data, parità, misurato/studiato).
Senza database: funzione pura."""
from datetime import datetime, timedelta, timezone

import pytest

from routes.quaderno_unico import _vince_account

UTC = timezone.utc
ROMA_INV = timezone(timedelta(hours=1))   # ora solare italiana come offset fisso


def _vecchia(acc, dev):
    """Il confronto di prima (#837), copiato qui per confronto."""
    def chiave(r):
        return (1 if r[0] == "misurato" else 0, r[1].timestamp() if r[1] else 0)
    return chiave(acc) >= chiave(dev)


# ── 1. caso limite: il float confonde microsecondi vicini ──────────────────────

@pytest.mark.parametrize("anno", [2243, 2300, 9999])
def test_caso_limite_il_float_sbaglia_il_datetime_no(anno):
    acc_q = datetime(anno, 6, 1, 12, 0, 0, 1, tzinfo=UTC)
    dev_q = acc_q + timedelta(microseconds=1)          # il telefono è più recente di 1 µs
    assert acc_q.timestamp() == dev_q.timestamp()      # il float non li distingue
    acc, dev = ("studiato", acc_q), ("studiato", dev_q)
    assert _vecchia(acc, dev) is True                  # prima: vinceva l'account (sbagliato)
    assert _vince_account(acc, dev) is False           # ora: vince il più recente, il telefono
    assert _vince_account(dev, acc) is True


def test_al_2026_il_microsecondo_si_vedeva_gia():
    q = datetime(2026, 12, 25, 10, 0, 0, 1, tzinfo=UTC)
    acc, dev = ("misurato", q), ("misurato", q + timedelta(microseconds=1))
    assert _vecchia(acc, dev) is False and _vince_account(acc, dev) is False


# ── 2. equivalenza nei casi normali ─────────────────────────────────────────────

OGGI = datetime(2026, 12, 25, 9, 30, tzinfo=UTC)
CASI = [
    # (acc, dev, atteso)
    (("misurato", OGGI), ("studiato", OGGI + timedelta(days=3)), True),     # misurato batte studiato
    (("studiato", OGGI + timedelta(days=3)), ("misurato", OGGI), False),
    (("studiato", OGGI), ("studiato", OGGI + timedelta(seconds=1)), False),  # più recente
    (("studiato", OGGI + timedelta(seconds=1)), ("studiato", OGGI), True),
    (("misurato", OGGI), ("misurato", OGGI), True),                         # parità: l'account
    (("misurato", None), ("misurato", OGGI), False),                        # senza data = più vecchio
    (("misurato", OGGI), ("misurato", None), True),
    (("studiato", None), ("studiato", None), True),                         # entrambi senza: l'account
    (("misurato", None), ("studiato", OGGI), True),                         # lo stato conta prima della data
    # stesso istante in due fusi: pari (il datetime aware li confronta per istante)
    (("studiato", datetime(2026, 12, 25, 10, 30, tzinfo=ROMA_INV)), ("studiato", OGGI), True),
    (("studiato", datetime(2026, 12, 25, 10, 29, tzinfo=ROMA_INV)), ("studiato", OGGI), False),
]


@pytest.mark.parametrize("acc,dev,atteso", CASI)
def test_equivalenza_col_confronto_di_prima(acc, dev, atteso):
    assert _vince_account(acc, dev) is atteso
    assert _vecchia(acc, dev) is atteso


def test_equivalenza_su_tante_coppie_di_oggi():
    stati = ("misurato", "studiato")
    base = datetime(2026, 1, 1, tzinfo=UTC)
    istanti = [None] + [base + timedelta(seconds=s, microseconds=u)
                        for s in (0, 1, 3600, 86400 * 200) for u in (0, 1, 999999)]
    n = 0
    for sa in stati:
        for sd in stati:
            for qa in istanti:
                for qd in istanti:
                    assert _vince_account((sa, qa), (sd, qd)) is _vecchia((sa, qa), (sd, qd)), (sa, qa, sd, qd)
                    n += 1
    assert n == 4 * len(istanti) ** 2
