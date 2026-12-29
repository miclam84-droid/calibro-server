"""Aiuto per i test della carta (PR onesta-utente): conferma, come farebbe il ristoratore con il
pulsante «Confermo» dell'editor, gli allergeni di tutte le voci confermabili di un menu.

Dalla PR onesta-utente la carta pubblica e il PDF mostrano allergeni e bollini come dichiarati
solo dopo la conferma del ristoratore. I test scritti prima verificano la resa di una carta
confermata (numeri, legenda, «Da verificare», segni e avvisi): la confermano con questa funzione,
passando dalla rotta vera. La resa SENZA conferma è in tests/test_onesta_carta_conferma.py."""


def mostrato(v):
    """Ciò che l'editor mostra per una voce (allergeni certi, possibili, bollini), nella forma che
    menu-nuovo.js manda con «Confermo» (revisione interna #870, P1)."""
    return {"allergeni": [a["id"] for a in v["certi"]],
            "possibili": [p["id"] for p in v["possibili"]],
            "dieta": dict(v["dieta"])}


def conferma_tutte(cli, mid, headers):
    r = cli.get(f"/v1/menu/{mid}", headers=headers)
    assert r.status_code == 200, r.get_json()
    confermate = 0
    for v in r.get_json()["allergeni_voci"]:
        if v["confermabile"] and not v["confermata"]:
            rc = cli.post(f"/v1/menu/{mid}/allergeni/conferma", headers=headers,
                          json={"indice": v["indice"], "impronta": v["impronta"],
                                "mostrato": mostrato(v)})
            assert rc.status_code == 200, rc.get_json()
            confermate += 1
    return confermate
