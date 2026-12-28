# AirBridge sul computer

Installazione con un comando: vedi il [README](../README.md#quick-start). Dal codice: `../scripts/run_desktop.sh` su Mac e Linux, `..\scripts\run_desktop.bat` su Windows
(la prima volta installa da solo quello che serve; su Windows serve Python, per esempio 3.12).

## Uso

1. **iPhone**: apri in Bluefy la pagina indicata nelle impostazioni, tocca `Collega` e scrivi il codice
   a 6 cifre che compare sul computer. Le volte dopo il codice non serve.
2. Scrivi in basso e premi Invio. `+` aggiunge schermata, immagine o PDF. `☰` apre le chat, `⋯` tutto il resto.
3. **Risposta rapida** (`Cmd` su Mac, `Ctrl` su Windows):
   `Shift+G` schermata, `Shift+V` appunti, `Shift+H` mostra o nasconde.
   Mentre la risposta è visibile: `Esc` chiude, `Shift+J` spiega, `Shift+K` riprova con l'immagine,
   `Shift+L` continua con una domanda. Anche il clic apre la spiegazione, il clic destro chiude.
4. Android: menu `⋯` > `Telefono Android`, `Cerca`, `Collega`, poi scrivi sul computer il codice che compare sul telefono (solo la prima volta).

## Come funziona la risposta rapida

Il testo della schermata viene letto sul computer (Vision su Mac, riconoscimento di Windows) e parte quello,
circa 1 KB, invece dell'immagine, circa 50 KB. Se nella schermata ci sono disegni, formule o testo incerto
parte l'immagine. In `Impostazioni > Invia` si può mandare sempre l'immagine. I tempi di ogni risposta sono in
`Impostazioni > Attività`. Le risposte restano nella chat `Risposte rapide`.

## Dati

Impostazioni e chat stanno in `~/.airbridge`. Al primo avvio della 3.0 quelle vecchie vengono copiate da questa
cartella; gli originali restano dove sono. La chiave API non arriva mai sul computer: resta sul telefono.

## Codice

| File | Cosa fa |
|---|---|
| `app.py` | avvio, invio, eventi dal telefono, barra dei menu |
| `main_window.py`, `settings_dialog.py`, `ui_common.py` | finestra, impostazioni, colori |
| `quick_flow.py`, `quick_reply.py` | passi della risposta rapida, riquadro della risposta |
| `screen_text.py`, `global_hotkeys.py` | lettura del testo, scorciatoie di sistema |
| `ble_client.py`, `airbridge_core.py` | Bluetooth, nucleo Rust del protocollo (`../protocol`) |
| `windows_peripheral.py` | il computer Windows come periferica per l'iPhone |
| `system_start.py` | una sola copia aperta, apertura all'accensione, aggiornamento |
| `settings_store.py`, `chat_sessions.py`, `runtime_dir.py` | dati |
| `pdf_context.py`, `context_store.py` | PDF e librerie |

Prove: `python -m unittest discover -s tests`, `python tests/ui/desktop_ui_check.py` e, su Mac o Windows,
`python tests/system/native_check.py`.
