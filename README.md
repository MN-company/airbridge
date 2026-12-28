# AirBridge

[![GitHub Pages](https://img.shields.io/badge/demo-live-2ea44f?style=for-the-badge&logo=githubpages&logoColor=white)](https://mn-company.github.io/bluetooth-gemini-chat/)
[![Android](https://img.shields.io/badge/Android-bridge-3DDC84?style=for-the-badge&logo=android&logoColor=white)](https://developer.android.com/)
[![Python](https://img.shields.io/badge/Python-desktop-3776AB?style=for-the-badge&logo=python&logoColor=white)](https://www.python.org/)
[![Kotlin](https://img.shields.io/badge/Kotlin-Android-7F52FF?style=for-the-badge&logo=kotlin&logoColor=white)](https://kotlinlang.org/)
[![OpenRouter](https://img.shields.io/badge/OpenRouter-any%20model-6467F2?style=for-the-badge)](https://openrouter.ai/)
[![BLE](https://img.shields.io/badge/BLE-GATT-0052CC?style=for-the-badge&logo=bluetooth&logoColor=white)](https://www.bluetooth.com/)

**A Bluetooth Low Energy bridge that lets your computer use any AI model through your phone: DeepSeek, Claude, GPT, Gemini and more.**

> **2.0** — new protocol core written in Rust ([spec](docs/protocol-v2.md)),
> iPhone bridge without installing an app of your own
> ([page](https://mn-company.github.io/bluetooth-gemini-chat/bridge/), needs the
> Bluefy browser), autodiscovery, tabbed settings. The desktop 2.0 still works
> with the Android app 0.2.x. **2.1** makes the bridge provider-neutral:
> OpenRouter by default, Google AI and any OpenAI-compatible service as options. Real-hardware testing of 2.0 is in progress: see
> the table at the end of the protocol spec.

AirBridge is an experimental cross-platform AI workflow. A phone
calls the AI service, while the desktop client connects to it over Bluetooth
Low Energy and sends prompts, screenshots, clipboard content,
images, PDFs, and local context.

The result is a lightweight desktop experience where the API key stays on the
phone, the desktop client remains simple, and AI requests can still work in
environments where a direct desktop-to-cloud workflow is inconvenient.

The repository is still named `bluetooth-gemini-chat` for compatibility with
release links and update checks, but the project is presented as AirBridge.

## Why it exists

Most AI desktop clients assume that the computer should own the model
connection directly. AirBridge explores a different architecture:

- keep API credentials isolated on the phone
- use BLE as a local transport layer between desktop and phone
- support quick multimodal requests from the desktop without building a full
  cloud backend
- allow multiple desktops to share the same phone-side AI bridge
- keep the desktop UI small, local, and easy to run

This makes the project useful as a prototype for constrained networks,
privacy-conscious workflows, local-first AI tools, accessibility overlays, and
cross-device automation.

## What it solves

- **API-key isolation**: the API key is configured on the phone instead of
  being copied into every desktop environment.
- **Multimodal desktop input**: send screenshots, clipboard content, images,
  PDF context, and typed prompts through the same BLE channel.
- **Cross-platform clients**: run the desktop client on macOS, Windows, or
  Linux while the phone acts as the AI bridge.
- **Multi-client routing**: several desktop clients can connect to the same
  Android phone, with responses streamed back to the correct requester.
- **Low-friction interaction**: global shortcuts, tray/menu bar behavior,
  overlays, reconnect logic, and model selection make the workflow usable
  during normal desktop work.

## Main capabilities

### Desktop client

- Python desktop app with a local chat interface
- BLE discovery, connection management, heartbeat, and auto-reconnect
- Prompt, screenshot, clipboard, image, and PDF submission
- Local PDF extraction and retrieval of relevant chunks
- Markdown rendering and progressive response streaming
- Multiple chats with persistent local history
- Global shortcuts for screenshot and clipboard workflows
- Overlay answers for quick, low-friction responses
- Tray/menu bar behavior on supported platforms
- GitHub release update checks and desktop packaging scripts

### iPhone bridge (web page)

| Service | Default model | Web search |
|---|---|---|
| **OpenRouter** (default) | `~deepseek/deepseek-flash-latest`, always the newest DeepSeek Flash | yes: OpenRouter's search engine; real Google Search only when a `google/…` model is selected |
| **Google AI** | first Gemini Flash available | yes: Google Search |
| **Other**, OpenAI-compatible | first in its list | no |

### Android bridge

The Android app (0.2.4) still supports Gemini only.

- Kotlin Android app acting as the BLE server
- Gemini API integration and model discovery
- Foreground BLE service with wake-lock handling
- Multi-client request queueing and response routing
- Binary framing and chunk reassembly for larger payloads
- Support for multimodal prompts, web search options, thinking settings, and
  cancellation
- In-app settings, permissions, and update checks

## Technical foundation

- **Transport**: Bluetooth Low Energy GATT
- **Desktop**: Python, Bleak, Tkinter, Pillow, pypdf
- **Android**: Kotlin, Android foreground service, coroutines, OkHttp
- **AI**: OpenRouter, Google AI or any OpenAI-compatible API, with streaming responses
- **Protocol**: custom binary framing, chunking, ping/pong heartbeat, and
  compressed prompt bundles
- **Packaging**: shell scripts and GitHub Actions for desktop bundles and
  Android APKs

## How the flow works

```mermaid
flowchart LR
    A["Desktop client"] --> B["Prompt, screenshot, image, PDF, or clipboard"]
    B --> C["BLE framing and chunking"]
    C --> D["Phone bridge"]
    D --> E["AI service: OpenRouter, Google AI, ..."]
    E --> D
    D --> F["Streamed response"]
    F --> A
```

The phone owns the AI connection. The desktop owns the interaction layer.
BLE is the bridge between the two.

## Platforms

- macOS
- Windows
- Linux
- iPhone (web page in Bluefy)
- Android

The desktop client is cross-platform. The bridge runs on the phone.

## Quick start

### Desktop

```bash
./scripts/setup_desktop.sh
./scripts/run_desktop.sh
```

### Android

```bash
./scripts/build_android_apk.sh
./scripts/install_android_apk.sh
```

### First-time setup with Android

1. Install and open the Android app.
2. Add a Gemini API key on the Android device.
3. Grant Bluetooth permissions and disable aggressive battery optimization if
   needed.
4. Open the desktop client.
5. Scan for the Android bridge, connect, and send a prompt.

### iPhone as the bridge (2.0)

The iPhone needs no app of ours and can be on a different network from the
computer: the only link is Bluetooth.

1. On the iPhone install the free browser **Bluefy** (Safari has no Web
   Bluetooth) and open
   `https://mn-company.github.io/bluetooth-gemini-chat/bridge/`.
2. Leave **OpenRouter** selected, paste a key created at
   <https://openrouter.ai/keys> and tap **Salva**. The key is stored only in
   that browser and sent only to the service you chose.
3. On the computer start the desktop app (connection mode *Automatico* or
   *iPhone*).
4. In the page tap **Collega**, choose "AirBridge", and type the 6-digit code
   the computer shows. Later connections need no code.

Keep the page in the foreground while you use it. The code stops other
devices from posing as your phone; it does not encrypt the Bluetooth traffic.
The library-of-documents feature is Android only.

## Useful paths

- Desktop app: `desktop/app.py`
- Desktop BLE client: `desktop/ble_client.py`
- Protocol core (Rust → WebAssembly): `protocol/`, spec in `docs/protocol-v2.md`
- Desktop binding of the core: `desktop/airbridge_core.py`
- iPhone bridge page: `docs/bridge/` (AI services: `docs/bridge/providers.js`)
- Rebuild the WebAssembly after changing the core: `scripts/build_protocol.sh`
- Android BLE service:
  `android/GeminiBluetoothBridge/app/src/main/java/com/example/geminibridge/BleKeepAliveService.kt`
- Android Gemini client:
  `android/GeminiBluetoothBridge/app/src/main/java/com/example/geminibridge/GeminiApiClient.kt`
- BLE architecture note: `docs/mesh-evaluation.md`

## Practical notes

- API usage and billing depend on the key configured on the phone. On OpenRouter each
  web search is billed on top of the model.
- macOS requires Bluetooth access; screenshot shortcuts may also require Screen
  Recording and Accessibility permissions.
- Some Android vendors, especially Xiaomi, MIUI, and HyperOS devices, may need
  battery optimization disabled for stable background BLE behavior.
- The current architecture uses single-hop BLE GATT. BLE Mesh was evaluated and
  intentionally left out because it would add complexity and latency for this
  request-response workflow.

## Project status

AirBridge is a working prototype close to a daily-use workflow:

- Android bridge
- desktop clients
- multi-client support
- multimodal requests
- PDF context
- streaming responses
- overlay answers
- configurable shortcuts
- cross-platform packaging

Remaining work is mainly product polish, stronger tests across operating
systems, release hardening, and clearer user onboarding.

## Responsible use

AirBridge is intended for legitimate personal productivity, local AI
experiments, accessibility workflows, and cross-device automation. Users are
responsible for respecting the rules of any environment where they use the
tool, protecting their API credentials, and handling uploaded content
appropriately.
