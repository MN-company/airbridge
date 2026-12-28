# Desktop BLE Chat Client

## Avvio

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```

## Uso

1. **Telefono Android**: `Cerca`, scegli il telefono, `Collega`. Le volte dopo si collega da solo.
2. **iPhone**: apri in Bluefy la pagina indicata in `Impostazioni > Connessione`, tocca `Collega`
   e scrivi il codice a 6 cifre che compare sul computer. Le volte dopo non serve il codice.
3. Scrivi la domanda e premi `Invia`; `Ferma` interrompe la risposta.
4. `PDF`, `Appunti`, `Schermata` aggiungono allegati, che compaiono come etichette sopra il riquadro
   di scrittura e si tolgono con la ✕.
5. La barra in basso mostra telefono collegato, tipo, versione del protocollo e qualità del collegamento.
6. `Impostazioni` è divisa in schede: Connessione, Modello, Documenti, Risposta rapida, Scorciatoie, Generale.
   Le impostazioni della 0.2.x vengono convertite da sole al primo avvio.

## Dettagli

- Usa `bleak` per connessione BLE.
- Usa `customtkinter` per l'interfaccia.
- Il protocollo è nel nucleo Rust (`../protocol`), usato tramite `airbridge_core.py` e `airbridge_protocol.wasm`.
- Modalità iPhone: il computer fa da periferica Bluetooth con `bless`.
- Supporta richieste multimodali (testo + immagine) con limite immagine lato desktop.
- Limite immagine corrente: circa 140 KB (target compressione ~56 KB).
- Se Pillow e disponibile, il client comprime/scala automaticamente immagini grandi per invio piu rapido.
- Supporta contesto PDF con estrazione locale (pypdf) e retrieval di chunk rilevanti per domanda.
- Per query PDF generiche (es. "di cosa parla il PDF?") usa fallback automatico sui chunk introduttivi.
- Supporta chat multiple con cronologia persistente (file `chat_sessions.json`).
- Rendering markdown nelle risposte Gemini (heading, code block, link cliccabili).
- Heartbeat ping/pong e auto-reconnect BLE per mantenere la sessione stabile.
- Mostra stima token prima invio e warning su richieste a rischio timeout.
- Mostra progress upload su payload BLE grandi (es. immagini).
- Supporta streaming progressivo delle risposte Gemini anche con web search (fallback automatici).
- Supporta Thinking Mode + Think Budget + thought trace (`includeThoughts`) nel payload API.
- Supporta stop generazione (`cancel`) dal bottone `STOP`.
- Supporta updater desktop (check release + download asset).
- Fix SSL updater: fallback certificati per ambienti dove il trust store non e disponibile nel bundle.
- Supporta quick action/shortcuts macOS via script `macos_quick_ask.sh` (vedi `QUICK_ACTION_SETUP.md`).
- Tenta install automatica della Quick Action macOS all'avvio; bottone `Install Right-click` per reinstall.
- Supporta hotkey globale via `pynput` su Windows/Linux; su macOS usa Apple Shortcuts.
- Su Linux (es. Arch) l'app parte anche senza `tkinterdnd2/tkdnd`: in quel caso drag & drop viene disabilitato automaticamente e restano disponibili i pulsanti `Attach Image` / `Add PDF`.
- Su macOS lo screenshot richiede permesso `Screen Recording` per Terminal/Python.
- Supporta tray/menu bar con azioni rapide: show/hide, shot+ask, clipboard+ask, reconnect.
- Su macOS la menu bar usa integrazione nativa AppKit (evita crash thread off-main).
