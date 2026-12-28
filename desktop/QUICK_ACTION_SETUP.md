# macOS Quick Action + Apple Shortcuts

All'avvio, l'app desktop installa automaticamente la Quick Action di testo e crea questi wrapper:

- `~/.airbridge/ask_airbridge.sh` -> invia testo selezionato
- `~/.airbridge/ask_airbridge_shot.sh` -> trigger screenshot+ask overlay
- `~/.airbridge/ask_airbridge_clipboard.sh` -> trigger clipboard+ask overlay
- `~/.airbridge/toggle_airbridge.sh` -> mostra/nasconde finestra chat

Tutti gli eventi rapidi passano da `~/.airbridge/quick_inbox.jsonl` (runtime condiviso, indipendente dalla cartella progetto).
Lo script installer copia anche `macos_quick_ask.sh/.py` in `~/.airbridge`, cosi i comandi continuano a funzionare anche su Mac diversi o app spostata.

## Quick Action (tasto destro testo)

1. Tieni aperta la chat desktop.
2. Seleziona testo in qualsiasi app.
3. Tasto destro -> `Quick Actions` -> `Chiedi ad AirBridge`.

## Apple Shortcuts (consigliato per hotkey macOS)

1. Apri `Shortcuts` e crea un nuovo shortcut.
2. Aggiungi `Run Shell Script` con comando:
   ```zsh
   /Users/$USER/.airbridge/ask_airbridge_shot.sh
   ```
3. Assegna scorciatoia tastiera (es. `Cmd+Shift+G`).

Opzionale: crea un secondo shortcut per toggle finestra con:

```zsh
/Users/$USER/.airbridge/toggle_airbridge.sh
```

Opzionale: crea un altro shortcut per clipboard+ask overlay:

```zsh
/Users/$USER/.airbridge/ask_airbridge_clipboard.sh
```

Le scorciatoie create con i vecchi percorsi (`~/.gemini_ble/...`) continuano a funzionare.

Shortcut pronti (iCloud):
- BLE clipboard: [https://www.icloud.com/shortcuts/ae088b6775b042e38ffab54275f46c0c](https://www.icloud.com/shortcuts/ae088b6775b042e38ffab54275f46c0c)
- BLE screenshot: [https://www.icloud.com/shortcuts/cd88dd6781a5427390f8034fe265a75b](https://www.icloud.com/shortcuts/cd88dd6781a5427390f8034fe265a75b)
