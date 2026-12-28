# Gemini AirBridge 2.0 — design

Data: 2026-12-28 · Stato: in attesa di approvazione

## Perché

Oggi il progetto funziona solo con un telefono Android che fa da ponte verso
Gemini. Il proprietario non ha più un Android per provare e ha un iPhone su cui
non può installare app proprie. Mac e iPhone stanno su reti diverse e la rete
del Mac non si può cambiare: l'unico collegamento possibile tra i due è il
Bluetooth. L'interesse principale è il protocollo; interfaccia e impostazioni
desktop vanno rinnovate nella stessa release.

## Obiettivi

1. **Protocollo v2**: versione dichiarata, integrità, ritrasmissione, stessi
   messaggi su qualunque collegamento Bluetooth, compatibile con la 0.2.x.
2. **iPhone come ponte verso l'AI** senza app propria: pagina web aperta nel
   browser Bluefy (App Store), che parla Bluetooth con il computer.
3. **Autodiscovery**: computer e telefono si trovano e si collegano da soli.
4. **Interfaccia desktop v2** e **impostazioni v2** (finestra a schede).
5. Versione **2.0.0** per desktop e Android.

## Non obiettivi

- App iOS nativa.
- Collegamenti via rete (Wi-Fi, hotspot, server di passaggio).
- Contenitori di documenti ("container") sul ponte iPhone nella 2.0: il ponte
  iPhone dichiara di non supportarli e il desktop disattiva quei comandi.
- Pubblicare la release/tag su GitHub: si prepara tutto, la pubblicazione la
  decide il proprietario.

## Anti-obiettivi

- Un desktop 2.0 che non parla più con un Android 0.2.x, o viceversa.
- La chiave Gemini che esce dal telefono (non deve mai passare dal computer né
  finire nella repo o nella pagina pubblicata).
- Dichiarare "funziona" ciò che non si è potuto provare su hardware reale.

## Vincoli

- In questo ambiente di sviluppo non c'è Bluetooth, macOS, Android SDK né un
  telefono. Si possono eseguire: test Python, test JavaScript (Node), la pagina
  in Chromium con Bluetooth simulato e Gemini simulato, e l'interfaccia desktop
  su Linux con schermo virtuale se Tk è installabile.
- Web Bluetooth (Bluefy) sa fare solo il lato "central": la pagina non può
  pubblicare un servizio. Quindi con l'iPhone è il computer a fare da
  "peripheral".
- Web Bluetooth richiede HTTPS e un tocco dell'utente per il primo
  collegamento; la pagina deve restare aperta in primo piano.
- `docs/` è pubblicata su GitHub Pages: la pagina ponte vive lì; questo
  documento sta in `design/` proprio per non finire sul sito.

## Approcci considerati (iPhone)

| Approccio | Pro | Contro | Esito |
|---|---|---|---|
| Pagina in Safari via rete locale + QR | niente da installare, provabile qui | richiede la stessa rete | scartato: reti diverse |
| Hotspot iPhone via Bluetooth/USB | niente da installare | aggiunge una rete al Mac | scartato |
| Server di passaggio su internet | niente Bluetooth | servizio da mantenere, Mac deve uscire su internet | scartato |
| App iOS nativa | soluzione pulita | Xcode + account sviluppatore | scartato |
| **Bluefy + computer come peripheral** | resta Bluetooth, rete del Mac intatta | un'app gratuita da installare, pagina in primo piano, non provabile qui | **scelto dal proprietario** |

## Protocollo v2 ("AirBridge Protocol 2")

Tre livelli. La specifica completa va scritta in `docs/protocol-v2.md`
(inglese, come il resto della documentazione) ed è parte della consegna.

### Ruoli

Due ruoli logici, indipendenti da chi fa il server Bluetooth:

- **bridge**: possiede la chiave e chiama Gemini (Android, oppure pagina iPhone)
- **client**: fa le domande (desktop)

Due topologie:

| Topologia | Peripheral (server GATT) | Central | Servizio |
|---|---|---|---|
| A — Android | telefono (bridge) | desktop (client) | UUID attuale `…1c01` (scrittura `…1c02`, notifiche `…1c03`) |
| B — iPhone | desktop (client) | pagina in Bluefy (bridge) | UUID nuovo `…1c11` (scrittura `…1c12`, notifiche `…1c13`) |

UUID diversi così un desktop in ascolto non viene scambiato per un telefono.

### Livello 1 — pacchetti

Il primo byte distingue le versioni, come già oggi (`0x01` = pacchetto v1,
`0xFE 0xFD` = ping binario). I pacchetti v2 iniziano con `0x02`:

```
ver(1)=2 | tipo(1) | id_trasporto(2) | indice(2) | totale(2) | dati…
```

Tipi: `DATA`, `ACK` (messaggio completo e integro), `NACK` (elenco di indici
mancanti), `PING`, `PONG`.

- **Integrità**: al contenuto di ogni messaggio si accoda un CRC32; si verifica
  a riassemblaggio completato.
- **Ritrasmissione**: chi riceve, se vede un buco (arriva l'ultimo pezzo o
  passano ~400 ms senza pezzi nuovi), manda `NACK` con gli indici mancanti; chi
  invia tiene il messaggio in memoria fino ad `ACK` o a una scadenza (~30 s) e
  rimanda solo quei pezzi. CRC sbagliato = `NACK` di tutto, una volta; poi
  errore al livello superiore. Sparisce l'attesa di 5 minuti.
- **Tipo di contenuto** in un byte in testa al messaggio riassemblato: JSON,
  JSON gzip, pacchetto binario (metadati + immagine). Sostituisce i prefissi
  magici `gz\x01` e `bgp2`, che restano accettati in v1.
- `PING`/`PONG` v2 portano timestamp come oggi.

### Livello 2 — sessione

Appena collegati, il **client** manda `hello` e il **bridge** risponde
`hello_ack`:

```json
{"type":"hello","messageId":"…","protocol":2,"role":"client",
 "app":"desktop","appVersion":"2.0.0","caps":["nack","crc","gzip","bundle"]}
```

`hello_ack` aggiunge: nome del dispositivo, `caps` del bridge (es.
`containers`, `web_search`, `thinking`, `images`), modello predefinito, e la
dimensione massima di pacchetto che il bridge accetta.

**Compatibilità (topologia A)**: `hello` viaggia in pacchetti v1. Un Android
0.2.x risponde con l'errore "Unsupported request type: hello" (comportamento
già presente): il desktop resta in v1 e tutto funziona come oggi. Stessa cosa
se non arriva risposta entro 2 s. Un Android 2.0 riceve pacchetti v1 senza
`hello` da un desktop vecchio e risponde in v1. Dopo `hello_ack` entrambi
passano ai pacchetti v2.

**Topologia B** è nuova: solo v2, nessun ripiego.

### Livello 3 — messaggi applicativi

Restano quelli di oggi con gli stessi campi: `prompt`, `partial`, `result`,
`error`, `status`, `cancel`, `list_containers`, `load_container`,
`container_list`, `container_ack`. Novità v2:

- `partial` porta un numero progressivo `seq` per accorgersi di buchi nello
  streaming; i messaggi sopra una soglia viaggiano gzip anche dal bridge al
  client.
- Il client usa le `caps` del bridge per attivare o spegnere funzioni
  (container, ricerca web, ragionamento).

### Vettori di prova condivisi

Un file `protocol/vectors.json` con esempi (messaggio → pacchetti, CRC, NACK,
negoziazione) usato dai test Python, JavaScript e Kotlin: le tre
implementazioni devono produrre e leggere gli stessi byte.

## Autodiscovery

- **Topologia A**: all'avvio e ogni volta che è scollegato, il desktop cerca il
  servizio; se trova un telefono già usato in passato si collega da solo. Un
  telefono mai visto va scelto dalla lista la prima volta.
- **Topologia B**: quando la modalità iPhone è attiva il desktop pubblica il
  servizio e aspetta. Sulla pagina, il primo collegamento richiede un tocco su
  "Collega" (obbligo di Web Bluetooth) e il selettore mostra solo computer
  AirBridge; finché la pagina resta aperta si ricollega da sola.
- Impostazione "Collegamento": **Automatico** (cerca un Android e insieme
  resta in ascolto per un iPhone; vince il primo che si collega), **Android**,
  **iPhone**.

## Abbinamento (proposta, da confermare)

In topologia B il desktop pubblica un servizio a cui chiunque nelle vicinanze
potrebbe collegarsi fingendosi il ponte, ricevendo domande, schermate e
documenti. Proposta:

- Al primo collegamento il desktop mostra un codice di 6 cifre; lo si digita
  sulla pagina. Da lì le due parti ricavano una chiave condivisa che salvano
  (desktop: file impostazioni; iPhone: memoria del browser).
- Ai collegamenti successivi `hello`/`hello_ack` contengono una prova di
  possesso della chiave (sfida e risposta HMAC); senza prova valida il desktop
  chiude il collegamento e non invia nulla.
- "Dimentica dispositivo" nella scheda Connessione.
- Non cifra il traffico: impedisce solo a un estraneo di farsi passare per il
  ponte. La cifratura dei messaggi è fuori dalla 2.0.
- Topologia A resta com'è oggi: collegamento automatico solo a un telefono già
  usato in passato; un telefono mai visto va scelto a mano la prima volta.

## Ponte iPhone (pagina web)

- Cartella `docs/bridge/`, pubblicata su GitHub Pages. HTML + JavaScript
  semplice, senza passaggi di build né dipendenze esterne.
- Schermata unica: campo chiave Gemini (salvata solo nel browser del
  telefono), scelta modello, pulsante "Collega", stato, registro attività.
- Riceve `prompt` (testo, immagine, contesto, memoria conversazione, ricerca
  web, ragionamento), chiama l'API Gemini in streaming, rimanda `partial` e
  `result`; gestisce `cancel`.
- Tiene lo schermo acceso dove il browser lo consente; avviso chiaro che la
  pagina deve restare aperta.
- Il desktop mostra indirizzo e QR code della pagina nella scheda Connessione.

## Desktop

- **Trasporto**: `ble_client.py` diviso in sessione v2 (indipendente dal
  collegamento) + due trasporti: central (Bleak, attuale) e peripheral (libreria
  `bless`, nuova dipendenza). Scelta del builder come organizzare i file.
- **Interfaccia v2**: stessa struttura (elenco chat, conversazione, campo di
  scrittura) ripulita; barra di stato unica con tipo di ponte collegato
  (Android/iPhone), versione protocollo e qualità del collegamento; allegati
  come etichette sopra il campo di scrittura; testi tutti in italiano.
- **Impostazioni v2**: finestra a schede — Generale, Modello, Overlay,
  Scorciatoie, Documenti, Connessione. File impostazioni con numero di versione
  e migrazione automatica delle impostazioni 0.2.x (nessun valore perso).
- `app.py` (≈5000 righe): si estraggono in file propri almeno finestra
  impostazioni e gestione impostazioni; non si riscrive il resto.

## Android

- Protocollo v2 in Kotlin (pacchetti, CRC, NACK, `hello_ack`), con v1 ancora
  accettato. Test unitari sui vettori condivisi.
- Schermata di stato con i computer collegati e la versione di protocollo di
  ciascuno; impostazioni con ricerca web, ragionamento, avvio automatico.
- Non provabile su dispositivo: va dichiarato nelle note di rilascio. La
  compilazione la verifica la CI già presente.

## Verifiche

| Cosa | Come | Dove |
|---|---|---|
| Protocollo Python | test unitari, perdita di pacchetti simulata, ripiego v1 | qui |
| Protocollo JS | test Node sugli stessi vettori | qui |
| Pagina ponte | Chromium con Bluetooth finto e Gemini finto, dall'inizio alla fine contro la sessione Python | qui |
| Interfaccia e impostazioni desktop | avvio su Linux con schermo virtuale, migrazione impostazioni | qui, se Tk installabile |
| Protocollo Kotlin + APK | test unitari e build | CI |
| Bluetooth reale Mac ↔ iPhone | prova manuale con lista di controllo | proprietario |

## Ordine dei lavori

1. Protocollo v2: specifica, vettori, Python, test.
2. Ponte iPhone: pagina + trasporto peripheral sul desktop + autodiscovery.
3. Impostazioni v2 e interfaccia v2 desktop.
4. Android v2.
5. Versione 2.0.0, README, note di rilascio con ciò che è provato e ciò che no.

## Decisioni prese da chi ha scritto il design (correggibili)

- **Piattaforme della modalità iPhone**: pensata e descritta per macOS.
  `bless` è una dipendenza facoltativa: se non si carica, la modalità iPhone
  non compare. Su Windows e Linux è offerta come "sperimentale".
- **CI**: si aggiungono ai workflow i test Python, JavaScript e Kotlin e
  l'esecuzione sulle pull request, così il codice Android viene almeno
  compilato e provato in automatico prima di arrivare su `main`.
- **Android 2.0 non provato su telefono**: il codice v2 entra nella repo e la
  CI produce l'APK, ma `dist/app-debug.apk` resta la 0.2.4 e le note di
  rilascio indicano la 0.2.4 come versione consigliata finché qualcuno non
  prova la 2.0 su un dispositivo. Il desktop 2.0 funziona con entrambe.
- **Dove arriva il lavoro**: sul ramo di sviluppo. La pagina ponte diventa
  raggiungibile dall'iPhone solo quando `docs/` arriva su `main` (GitHub Pages
  pubblica da lì): la prova reale su iPhone richiede quindi una pull request
  unita, decisione del proprietario.

## Lasciato al builder

Valori esatti di scadenze e soglie, dimensione dei pacchetti in topologia B
(partire prudenti, ~180 byte, e renderla regolabile), organizzazione dei file,
aspetto di dettaglio dell'interfaccia nel rispetto di ciò che l'app usa già
(CustomTkinter, tema scuro).

## Rischi dichiarati

- `bless` su macOS e Bluefy su iPhone non sono provabili qui: la prima prova
  reale può richiedere un giro di correzioni.
- Bluefy sospende la pagina in background: il ponte iPhone funziona solo a
  schermo acceso e pagina in primo piano.

## Aggiornamento dopo l'approvazione (stesso giorno)

Cosa è cambiato rispetto al testo qui sopra, e perché:

- **Protocollo scritto in Rust**, su richiesta. Un solo nucleo (`protocol/`), compilato in
  WebAssembly e usato identico dal desktop e dalla pagina dell'iPhone. Sostituisce l'idea dei
  vettori di prova condivisi tra più implementazioni: l'implementazione è una sola.
- **Chi parla per primo**: è sempre il lato che apre il collegamento Bluetooth (il "central") a
  mandare `hello`. Così vale la stessa regola per Android e iPhone.
- **Ricarica della pagina**: `hello` usa sempre il numero di messaggio 0 e azzera il collegamento,
  così il computer può restare acceso mentre la pagina viene ricaricata.
- **App Android**: resta alla 0.2.4. Il desktop 2.0 ci parla con il protocollo vecchio, in automatico.
  Portare il protocollo 2 su Android è rimandato: senza un telefono Android non si può provare.
- Specifica aggiornata: `docs/protocol-v2.md`.
