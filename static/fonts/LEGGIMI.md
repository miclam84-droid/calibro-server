# Font serviti dal nostro server

Nessuna pagina chiede font a Google o ad altri domini (criterio di lancio C6). I file woff2
vengono da @fontsource, solo sottoinsiemi `latin` e `latin-ext`; ogni cartella di famiglia
contiene la sua licenza `OFL.txt` (SIL Open Font License 1.1). La cartella `carta/` contiene
solo CSS, nessun font.

Come leggere i pesi: un file `-wght-` o `-opsz-` è **variabile** e copre un intervallo
continuo; i CSS hanno una regola `@font-face` per ogni peso dichiarato e il browser imposta
l'asse a quel peso (verificato nel browser il 23/12, PR #815, secondo giro). Un file con il
peso nel nome (`-500-`, `-700-`) è **statico**: contiene solo quel peso.

Il nome interno di alcuni file variabili («Archivo SemiBold», «Fraunces 9pt Black»,
«Space Grotesk Light») è il nome dell'istanza predefinita del file, non il peso che si vede:
il browser usa il nome di `font-family` del CSS e il peso richiesto.

## File in uso

| File (sotto `static/fonts/`) | Caricato da | Peso contenuto | Licenza |
|---|---|---|---|
| `hanken-grotesk/hanken-grotesk-latin[-ext]-wght-normal.woff2` | `fonts.css` (400-700), `carta/classica.css` e `carta/espressiva.css` (400-600) | variabile 100-900 | `hanken-grotesk/OFL.txt` |
| `schibsted-grotesk/schibsted-grotesk-latin[-ext]-wght-normal.woff2` | `fonts.css` (500-800) | variabile 400-900 | `schibsted-grotesk/OFL.txt` |
| `fraunces/fraunces-latin[-ext]-opsz-normal.woff2` | `carta/classica.css`, `carta/osteria.css` (400-600) | variabile wght 100-900, opsz 9-144 | `fraunces/OFL.txt` |
| `fraunces/fraunces-latin[-ext]-opsz-italic.woff2` | `carta/classica.css` (400, 500), `carta/osteria.css` (400) | variabile wght 100-900, opsz 9-144 | `fraunces/OFL.txt` |
| `instrument-serif/instrument-serif-latin[-ext]-400-normal.woff2` | `carta/espressiva.css` (400) | statico 400 | `instrument-serif/OFL.txt` |
| `instrument-serif/instrument-serif-latin[-ext]-400-italic.woff2` | `carta/espressiva.css` (400 corsivo) | statico 400 corsivo | `instrument-serif/OFL.txt` |
| `playfair-display/playfair-display-latin[-ext]-wght-normal.woff2` | `carta/grazia.css` (400-600) | variabile 400-900 | `playfair-display/OFL.txt` |
| `playfair-display/playfair-display-latin[-ext]-wght-italic.woff2` | `carta/grazia.css` (400 corsivo) | variabile 400-900 | `playfair-display/OFL.txt` |
| `inter/inter-latin[-ext]-wght-normal.woff2` | `carta/grazia.css`, `carta/moderna.css` (400-600); anche `../matter-ds-reset.css` e `templates/index2.html` (vedi residui) | variabile 100-900 | `inter/OFL.txt` |
| `space-grotesk/space-grotesk-latin[-ext]-wght-normal.woff2` | `carta/moderna.css` (400-700); anche `../matter-ds-reset.css` e `templates/index2.html` | variabile 300-700 | `space-grotesk/OFL.txt` |
| `archivo/archivo-latin[-ext]-wght-normal.woff2` | `carta/griglia.css` (400-700) | variabile 100-900 | `archivo/OFL.txt` |
| `space-mono/space-mono-latin[-ext]-400-normal.woff2` | `carta/spacemono.css` (400); anche `../matter-ds-reset.css` | statico 400 | `space-mono/OFL.txt` |
| `space-mono/space-mono-latin[-ext]-700-normal.woff2` | `carta/spacemono.css` (700); anche `../matter-ds-reset.css` | statico 700 | `space-mono/OFL.txt` |
| `Inter-Regular.ttf` | `routes/menu_builder.py` (PDF del menu, reportlab, lato server); anche `../matter.css` e preload in `templates/index.html` | statico 400 (nome interno «Inter 18pt») | OFL, testo in `inter/OFL.txt` |
| `SpaceGrotesk-Bold.ttf` | `routes/menu_builder.py` (PDF del menu, reportlab, lato server); anche `../matter.css` e preload in `templates/index.html` | statico 700 | OFL, testo in `space-grotesk/OFL.txt` |

I CSS di `carta/` li sceglie `routes/menu_grafica.py` (carta del menu pubblica);
`fonts.css` lo linkano le pagine del frontend nuovo e lo importa `../matter-v5.css`.

Anomalie note, precedenti alla PR #815 (non corrette di proposito): in `../matter.css`
`SpaceGrotesk-Bold.ttf` è dichiarato `font-weight:600 700` ma contiene solo il 700, quindi il
600 si vede uguale al 700; `Inter-Regular.ttf` è dichiarato `400 500` ma contiene solo il 400,
quindi il 500 si vede uguale al 400.

## Residui (file non serviti da nessuna pagina raggiungibile)

| File | Unico CSS/template che lo carica | Perché è un residuo |
|---|---|---|
| `jetbrains-mono/jetbrains-mono-latin[-ext]-wght-normal.woff2` (2 file) | `templates/index2.html` | `/app2` reindirizza a `/nuovo` (`routes/pwa.py`); nessun `render_template("index2.html")` nel codice. Il template resta su disco per un eventuale ritorno indietro. |
| `ibm-plex-mono/ibm-plex-mono-latin[-ext]-{500,600,700}-normal.woff2` (6 file) | `../matter.css` | i file sono dichiarati e si caricano davvero quando `matter.css` è in pagina, ma `matter.css` lo linkano solo `templates/index.html` (`/app` reindirizza a `/nuovo`) e `templates/menu-builder-nuovo.html` (`/menu-builder-nuovo` reindirizza a `/menu-nuovo`). |

Per lo stesso motivo anche `../matter-ds-reset.css` (linkato solo da `templates/index.html`)
oggi non arriva a nessuna pagina; i suoi file però sono in uso da `carta/`.

Proposta: togliere i residui insieme ai template di ritorno indietro (`index.html`,
`index2.html`, `menu-builder-nuovo.html`) quando si decide di eliminarli; finché restano, i
font restano con loro, così un ritorno indietro non perde i caratteri.
