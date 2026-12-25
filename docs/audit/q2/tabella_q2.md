# Q2 — guida pane nel contesto: prima → dopo

PRIMA = `routes/chat.py` al commit `476ccda`; DOPO = cartella di lavoro. Nessuna AI, nessun database: solo `_dominio_domanda` + `_contesto_knowledge_module`.

## Testo della guida pane (intervento A)

- prima: «la temperatura finale impasto conta più dell'orologio (mira 24-26°C)»
- dopo: «la temperatura dell'impasto a fine impastamento conta più dell'orologio: 24-26°C negli impasti diretti (non è la temperatura da raggiungere dopo il frigo e non vale per sfoglia e croissant, che si lavorano freddi)»

## F1, F2, F3 (risposte del 16/12) (3)

| Caso | Domanda | Scenario | Pane prima | Pane dopo | Atteso dopo | Esito |
|---|---|---|---|---|---|---|
| 16/12-F1 | La mia focaccia viene gommosa e con pochi alveoli. Impasto al 75% di i | contesto registrato | sì | sì | sì | ok |
| 16/12-F2 | Pizza in teglia con farina W300 e 48 ore di maturazione a 4 gradi: qua | contesto registrato | sì | sì | sì | ok |
| 16/12-F3 | I miei croissant perdono burro in forno e vengono piatti. Dove sbaglio | contesto registrato | sì | no | no | ok |

## Gli 8 casi fuori tema (guida pane entrata per il settore del fenomeno) (8)

| Caso | Domanda | Scenario | Pane prima | Pane dopo | Atteso dopo | Esito |
|---|---|---|---|---|---|---|
| 16/12-F3 | I miei croissant perdono burro in forno e vengono piatti. Dove sbaglio | contesto registrato | sì | no | no | ok |
| 16/12-B2 | Voglio uno sciroppo di zucchero 2:1 che non cristallizzi in frigo. Com | contesto registrato | sì | no | no | ok |
| 16/12-B3 | Posso preparare il succo di lime la mattina per tutta la serata? Cambi | contesto registrato | sì | no | no | ok |
| collaudo-H09 | Il mio sciroppo di zucchero cristallizza, perché? | contesto registrato | sì | no | no | ok |
| collaudo-H18 | I miei biscotti si allargano troppo, perché? | contesto registrato | sì | no | no | ok |
| collaudo-H24 | Il riso avanzato ieri, lasciato fuori tutta la notte, si può riscaldar | contesto registrato | sì | no | no | ok |
| collaudo-H29 | Le mie patatine fritte vengono molli, perché? | contesto registrato | sì | no | no | ok |
| collaudo-S09 | Il mio sciroppo di zucchero cristallizza, perché? | contesto registrato | sì | no | no | ok |

## Panificazione nel collaudo (guida entrata per parole) (8)

| Caso | Domanda | Scenario | Pane prima | Pane dopo | Atteso dopo | Esito |
|---|---|---|---|---|---|---|
| collaudo-H10 | La mia focaccia dopo due ore diventa gommosa, perché? | contesto registrato | sì | sì | sì | ok |
| collaudo-H11 | Il mio impasto non lievita, perché? | contesto registrato | sì | sì | sì | ok |
| collaudo-H12 | Perché il pane in frigo diventa raffermo prima? | contesto registrato | sì | sì | sì | ok |
| collaudo-H17 | Il sale uccide il lievito se lo metto a contatto? | contesto registrato | sì | sì | sì | ok |
| collaudo-S10 | La mia focaccia dopo due ore diventa gommosa, perché? | contesto registrato | sì | sì | sì | ok |
| collaudo-S11 | Il mio impasto non lievita, perché? | contesto registrato | sì | sì | sì | ok |
| collaudo-S12 | Perché il pane in frigo diventa raffermo prima? | contesto registrato | sì | sì | sì | ok |
| collaudo-S17 | Il sale uccide il lievito se lo metto a contatto? | contesto registrato | sì | sì | sì | ok |

## Panificazione: 16 domande nuove, la guida DEVE entrare (32)

| Caso | Domanda | Scenario | Pane prima | Pane dopo | Atteso dopo | Esito |
|---|---|---|---|---|---|---|
| P01 | La mia focaccia in teglia resta pallida sotto e si attacca al fondo: c | fenomeno di panificazione | sì | sì | sì | ok |
| P01 | La mia focaccia in teglia resta pallida sotto e si attacca al fondo: c | fenomeno neutro | sì | sì | sì | ok |
| P02 | Pizza tonda nel forno di casa a 250 gradi: quanto sottile la stendo e  | fenomeno di panificazione | sì | sì | sì | ok |
| P02 | Pizza tonda nel forno di casa a 250 gradi: quanto sottile la stendo e  | fenomeno neutro | sì | sì | sì | ok |
| P03 | Il mio impasto si strappa appena provo ad allargarlo, perché? | fenomeno di panificazione | sì | sì | sì | ok |
| P03 | Il mio impasto si strappa appena provo ad allargarlo, perché? | fenomeno neutro | sì | sì | sì | ok |
| P04 | Con 5 grammi di lievito di birra per chilo, quanto deve durare la liev | fenomeno di panificazione | sì | sì | sì | ok |
| P04 | Con 5 grammi di lievito di birra per chilo, quanto deve durare la liev | fenomeno neutro | sì | sì | sì | ok |
| P05 | Che idratazione uso per una ciabatta con farina W260? | fenomeno di panificazione | sì | sì | sì | ok |
| P05 | Che idratazione uso per una ciabatta con farina W260? | fenomeno neutro | sì | sì | sì | ok |
| P06 | La biga la lascio 16 o 24 ore? Che differenza fa sul risultato? | fenomeno di panificazione | sì | sì | sì | ok |
| P06 | La biga la lascio 16 o 24 ore? Che differenza fa sul risultato? | fenomeno neutro | sì | sì | sì | ok |
| P07 | Il mio poolish sa di acido dopo una notte, è normale? | fenomeno di panificazione | sì | sì | sì | ok |
| P07 | Il mio poolish sa di acido dopo una notte, è normale? | fenomeno neutro | sì | sì | sì | ok |
| P08 | Come rinfresco il lievito madre il giorno prima di usarlo? | fenomeno di panificazione | sì | sì | sì | ok |
| P08 | Come rinfresco il lievito madre il giorno prima di usarlo? | fenomeno neutro | sì | sì | sì | ok |
| P09 | Il glutine non si sviluppa e il test del velo non riesce mai: cosa cam | fenomeno di panificazione | sì | sì | sì | ok |
| P09 | Il glutine non si sviluppa e il test del velo non riesce mai: cosa cam | fenomeno neutro | sì | sì | sì | ok |
| P10 | Quanto sale metto su un chilo di semola rimacinata per un pane di gran | fenomeno di panificazione | sì | sì | sì | ok |
| P10 | Quanto sale metto su un chilo di semola rimacinata per un pane di gran | fenomeno neutro | sì | sì | sì | ok |
| P11 | Le mie pagnotte si allargano invece di crescere in altezza, perché? | fenomeno di panificazione | sì | sì | sì | ok |
| P11 | Le mie pagnotte si allargano invece di crescere in altezza, perché? | fenomeno neutro | no | sì | sì | ok |
| P12 | La mollica mi viene compatta e senza alveoli, cosa sbaglio? | fenomeno di panificazione | sì | sì | sì | ok |
| P12 | La mollica mi viene compatta e senza alveoli, cosa sbaglio? | fenomeno neutro | no | sì | sì | ok |
| P13 | La ciabatta mi viene piatta: devo fare più pieghe? | fenomeno di panificazione | sì | sì | sì | ok |
| P13 | La ciabatta mi viene piatta: devo fare più pieghe? | fenomeno neutro | no | sì | sì | ok |
| P14 | La baguette appena fredda ha la crosta morbida, perché? | fenomeno di panificazione | sì | sì | sì | ok |
| P14 | La baguette appena fredda ha la crosta morbida, perché? | fenomeno neutro | no | sì | sì | ok |
| P15 | Dopo l'appretto in cella le mie forme collassano quando le inforno, pe | fenomeno di panificazione | sì | sì | sì | ok |
| P15 | Dopo l'appretto in cella le mie forme collassano quando le inforno, pe | fenomeno neutro | no | sì | sì | ok |
| P16 | Idratazione al 70% o all'80%: cosa cambia nella struttura interna? | fenomeno di panificazione | sì | sì | sì | ok |
| P16 | Idratazione al 70% o all'80%: cosa cambia nella struttura interna? | fenomeno neutro | no | sì | sì | ok |

## Sfoglia e croissant: domande nuove (3)

| Caso | Domanda | Scenario | Pane prima | Pane dopo | Atteso dopo | Esito |
|---|---|---|---|---|---|---|
| S01 | Quando lamino la sfoglia il burro si spezza a scaglie, perché? | fenomeno di panificazione | sì | no | no | ok |
| S02 | Il mio impasto da croissant esce dal frigo troppo duro per laminarlo,  | fenomeno di panificazione | sì | sì | sì | ok |
| S02 | Il mio impasto da croissant esce dal frigo troppo duro per laminarlo,  | fenomeno neutro | sì | sì | sì | ok |

## Negativi «mollica» fuori dal pane: la guida pane NON deve entrare (12)

| Caso | Domanda | Settori fenomeni | Guida prima | Guida dopo | Attesa dopo | Esito |
|---|---|---|---|---|---|---|
| NM1 | Per le polpette ammollo la mollica nel latte: quanto la strizzo perché | panificazione | PANE | — | — | ok |
| NM1 | Per le polpette ammollo la mollica nel latte: quanto la strizzo perché | matter | — | — | — | ok |
| NM2 | Polpette al sugo con mollica di pane raffermo ammollata nel latte: per | panificazione | PANE | — | — | ok |
| NM2 | Polpette al sugo con mollica di pane raffermo ammollata nel latte: per | matter | PANE | — | — | ok |
| NM3 | Gratin di cozze: la crosta di mollica e pecorino resta chiara, devo al | panificazione | PANE | — | — | ok |
| NM3 | Gratin di cozze: la crosta di mollica e pecorino resta chiara, devo al | matter | — | — | — | ok |
| NM4 | Peperoni ripieni con mollica, capperi e olive: il ripieno mi viene asc | panificazione | PANE | — | — | ok |
| NM4 | Peperoni ripieni con mollica, capperi e olive: il ripieno mi viene asc | matter | — | — | — | ok |
| NM5 | Cotoletta: se uso la mollica fresca al posto del pangrattato la panatu | panificazione | PANE | — | — | ok |
| NM5 | Cotoletta: se uso la mollica fresca al posto del pangrattato la panatu | matter | — | — | — | ok |
| NM6 | Mollica di pane tostata in padella con le alici per condire la pasta:  | panificazione | PANE | — | — | ok |
| NM6 | Mollica di pane tostata in padella con le alici per condire la pasta:  | matter | PANE | — | — | ok |

## Negativi «idratazione/idratare» fuori dal pane: la guida pane NON deve entrare (18)

| Caso | Domanda | Settori fenomeni | Guida prima | Guida dopo | Attesa dopo | Esito |
|---|---|---|---|---|---|---|
| NI1 | Ceci secchi: quante ore di idratazione in acqua fredda prima della cot | panificazione | PANE | — | — | ok |
| NI1 | Ceci secchi: quante ore di idratazione in acqua fredda prima della cot | matter | — | — | — | ok |
| NI2 | Fagioli borlotti secchi: l'idratazione in frigo o a temperatura ambien | panificazione | PANE | — | — | ok |
| NI2 | Fagioli borlotti secchi: l'idratazione in frigo o a temperatura ambien | matter | — | — | — | ok |
| NI3 | Colla di pesce: quanto tempo di idratazione in acqua fredda e quanta a | panificazione | PANE | — | — | ok |
| NI3 | Colla di pesce: quanto tempo di idratazione in acqua fredda e quanta a | matter | — | — | — | ok |
| NI4 | Semi di chia: quanto li lascio in idratazione nel latte di mandorla pe | panificazione | PANE | — | — | ok |
| NI4 | Semi di chia: quanto li lascio in idratazione nel latte di mandorla pe | matter | — | — | — | ok |
| NI5 | Pasta fresca all'uovo: l'idratazione giusta la regolo con i tuorli o a | panificazione | PANE | — | — | ok |
| NI5 | Pasta fresca all'uovo: l'idratazione giusta la regolo con i tuorli o a | matter | — | — | — | ok |
| NI6 | Riso per sushi: quanti minuti di idratazione dopo il lavaggio prima di | panificazione | PANE | — | — | ok |
| NI6 | Riso per sushi: quanti minuti di idratazione dopo il lavaggio prima di | matter | — | — | — | ok |
| NI7 | Funghi porcini secchi: come faccio l'idratazione senza perdere aroma? | panificazione | PANE | — | — | ok |
| NI7 | Funghi porcini secchi: come faccio l'idratazione senza perdere aroma? | matter | — | — | — | ok |
| NI8 | Cocktail con semi di basilico: quanto tempo di idratazione prima di se | panificazione | BAR | BAR | BAR | ok |
| NI8 | Cocktail con semi di basilico: quanto tempo di idratazione prima di se | matter | BAR | BAR | BAR | ok |
| NI9 | Devo idratare la gelatina in fogli in acqua fredda o calda? | panificazione | PANE | — | — | ok |
| NI9 | Devo idratare la gelatina in fogli in acqua fredda o calda? | matter | — | — | — | ok |

## Tutti gli altri casi noti: la guida non deve cambiare (54)

| Caso | Domanda | Settori fenomeni | Guida prima | Guida dopo | Attesa dopo | Esito |
|---|---|---|---|---|---|---|
| 16/12-B1 | Il mio Negroni a fine serata sa acquoso e piatto. Lo faccio stirred co | bar | BAR | BAR | BAR | ok |
| 16/12-B4 | Fammi un file Excel con il costo per drink di Gin Tonic, Negroni e Spr | bar | BAR | BAR | BAR | ok |
| 16/12-F4 | Il pane mi esce con la crosta che si stacca dalla mollica, come una bo | matter | PANE | PANE | PANE | ok |
| 16/12-C1 | La maionese mi impazzisce spesso. Perché succede e come la recupero qu | — | CUCINA | CUCINA | CUCINA | ok |
| 16/12-C2 | Petto d'anatra rosa: a che temperatura al cuore lo tolgo dal fuoco e q | cucina | CUCINA | CUCINA | CUCINA | ok |
| 16/12-C3 | Il mio risotto diventa colloso invece che all'onda. Perché? | — | — | — | — | ok |
| 16/12-C4 | Scrivimi in PDF la scheda tecnica della carbonara per la brigata: gram | — | — | — | — | ok |
| collaudo-H00 | Il mio Negroni mescolato è troppo acquoso, perché? | bar | BAR | BAR | BAR | ok |
| collaudo-H01 | Il mio whisky sour è troppo dolce: come lo bilancio? | bar, trasversale, cucina | BAR | BAR | BAR | ok |
| collaudo-H02 | Perché il ghiaccio del freezer è torbido e quello da cocktail traspare | bar | BAR | BAR | BAR | ok |
| collaudo-H03 | Perché uno shakerato è più torbido e più diluito di un mescolato? | bar, bar, matter, bar, cross, bar | BAR | BAR | BAR | ok |
| collaudo-H04 | Uso l'albume nei sour: perché il dry shake aiuta la schiuma? È sicuro? | panificazione | BAR | BAR | BAR | ok |
| collaudo-H05 | Perché il mio cocktail con soda si sgonfia subito? | bar, trasversale, bar | BAR | BAR | BAR | ok |
| collaudo-H06 | Come calcolo la gradazione finale di un drink? | — | BAR | BAR | BAR | ok |
| collaudo-H07 | Perché il fat-washing funziona? | cross | — | — | — | ok |
| collaudo-H08 | Il mio infuso di peperoncino nella vodka è diventato troppo piccante i | bar | BAR | BAR | BAR | ok |
| collaudo-H13 | La mia meringa piange, perché? | pasticceria | PASTICCERIA | PASTICCERIA | PASTICCERIA | ok |
| collaudo-H14 | Perché devo temperare il cioccolato? | pasticceria | PASTICCERIA | PASTICCERIA | PASTICCERIA | ok |
| collaudo-H15 | La crema pasticcera il giorno dopo diventa liquida, perché? | pasticceria | PASTICCERIA | PASTICCERIA | PASTICCERIA | ok |
| collaudo-H16 | Il mio pan di spagna si sgonfia uscito dal forno, perché? | cucina | PASTICCERIA | PASTICCERIA | PASTICCERIA | ok |
| collaudo-H19 | Il caramello cristallizza mentre cuoce, perché? | pasticceria | PASTICCERIA | PASTICCERIA | PASTICCERIA | ok |
| collaudo-H20 | La maionese è impazzita: perché e come la recupero? | cucina | CUCINA | CUCINA | CUCINA | ok |
| collaudo-H21 | La mia carne in umido resta dura, perché? | cucina | CUCINA | CUCINA | CUCINA | ok |
| collaudo-H22 | Perché far riposare la carne dopo la cottura? | cucina | CUCINA | CUCINA | CUCINA | ok |
| collaudo-H23 | Come raffreddo in sicurezza una pentola di brodo? | tecnologie | CUCINA | CUCINA | CUCINA | ok |
| collaudo-H25 | La mia olandese si separa, perché? | cucina | CUCINA | CUCINA | CUCINA | ok |
| collaudo-H26 | Perché i fagiolini diventano grigi in cottura? | cucina | CUCINA | CUCINA | CUCINA | ok |
| collaudo-H27 | Perché la carne non rosola in padella? | cucina | CUCINA | CUCINA | CUCINA | ok |
| collaudo-H28 | Posso cuocere il pollo sottovuoto a 60 °C? | matter | — | — | — | ok |
| collaudo-S00 | Il mio Negroni mescolato è troppo acquoso, perché? | bar | BAR | BAR | BAR | ok |
| collaudo-S01 | Il mio whisky sour è troppo dolce: come lo bilancio? | bar, trasversale, cucina | BAR | BAR | BAR | ok |
| collaudo-S02 | Perché il ghiaccio del freezer è torbido e quello da cocktail traspare | bar | BAR | BAR | BAR | ok |
| collaudo-S03 | Perché uno shakerato è più torbido e più diluito di un mescolato? | bar, bar, matter, bar, cross, bar | BAR | BAR | BAR | ok |
| collaudo-S04 | Uso l'albume nei sour: perché il dry shake aiuta la schiuma? È sicuro? | panificazione | BAR | BAR | BAR | ok |
| collaudo-S05 | Perché il mio cocktail con soda si sgonfia subito? | bar, trasversale, bar | BAR | BAR | BAR | ok |
| collaudo-S06 | Come calcolo la gradazione finale di un drink? | — | BAR | BAR | BAR | ok |
| collaudo-S07 | Perché il fat-washing funziona? | cross | — | — | — | ok |
| collaudo-S08 | Il mio infuso di peperoncino nella vodka è diventato troppo piccante i | bar | BAR | BAR | BAR | ok |
| collaudo-S13 | La mia meringa piange, perché? | pasticceria | PASTICCERIA | PASTICCERIA | PASTICCERIA | ok |
| collaudo-S14 | Perché devo temperare il cioccolato? | pasticceria | PASTICCERIA | PASTICCERIA | PASTICCERIA | ok |
| collaudo-S15 | La crema pasticcera il giorno dopo diventa liquida, perché? | pasticceria | PASTICCERIA | PASTICCERIA | PASTICCERIA | ok |
| collaudo-S16 | Il mio pan di spagna si sgonfia uscito dal forno, perché? | cucina | PASTICCERIA | PASTICCERIA | PASTICCERIA | ok |
| collaudo-S18 | I miei biscotti si allargano troppo, perché? | matter | — | — | — | ok |
| collaudo-S19 | Il caramello cristallizza mentre cuoce, perché? | pasticceria | PASTICCERIA | PASTICCERIA | PASTICCERIA | ok |
| collaudo-S20 | La maionese è impazzita: perché e come la recupero? | cucina | CUCINA | CUCINA | CUCINA | ok |
| collaudo-S21 | La mia carne in umido resta dura, perché? | cucina | CUCINA | CUCINA | CUCINA | ok |
| collaudo-S22 | Perché far riposare la carne dopo la cottura? | cucina | CUCINA | CUCINA | CUCINA | ok |
| collaudo-S23 | Come raffreddo in sicurezza una pentola di brodo? | tecnologie | CUCINA | CUCINA | CUCINA | ok |
| collaudo-S24 | Il riso avanzato ieri, lasciato fuori tutta la notte, si può riscaldar | tecnologie | — | — | — | ok |
| collaudo-S25 | La mia olandese si separa, perché? | cucina | CUCINA | CUCINA | CUCINA | ok |
| collaudo-S26 | Perché i fagiolini diventano grigi in cottura? | cucina | CUCINA | CUCINA | CUCINA | ok |
| collaudo-S27 | Perché la carne non rosola in padella? | cucina | CUCINA | CUCINA | CUCINA | ok |
| collaudo-S28 | Posso cuocere il pollo sottovuoto a 60 °C? | matter | — | — | — | ok |
| collaudo-S29 | Le mie patatine fritte vengono molli, perché? | trasversale | — | — | — | ok |

## Totali

- righe controllate: 137; esito atteso dopo: 137/137
- guida pane presente: prima 64, dopo 45
- controlli falliti: 0
