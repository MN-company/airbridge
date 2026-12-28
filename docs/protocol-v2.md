# AirBridge Protocol 2

Wire format and behaviour of the link between a **bridge** (the phone: owns the
API key and calls the AI service) and a **client** (the desktop). The reference
implementation is the Rust crate in [`/protocol`](../protocol), compiled to
WebAssembly and used unchanged by the desktop app (`desktop/airbridge_core.py`)
and by the iPhone bridge page (`docs/bridge/protocol.js`).

Status: implemented and covered by automated tests (`cargo test`,
`tests/e2e`). See "What is verified" at the end for what has and has not been
run on real hardware.

## 1. Transports

The protocol only needs an unreliable, packet-oriented link with a known
maximum packet size. Two BLE GATT layouts are defined.

| | A — Android bridge | B — iPhone bridge (web page) |
|---|---|---|
| GATT peripheral | phone | desktop |
| GATT central | desktop | phone (Web Bluetooth, e.g. Bluefy) |
| Service | `8e7f1f10-6c7a-4a89-b2e8-4e20f4f31c01` | `8e7f1f10-6c7a-4a89-b2e8-4e20f4f31c11` |
| Central → peripheral (write) | `…1c02` | `…1c12` |
| Peripheral → central (notify) | `…1c03` | `…1c13` |
| Legacy (protocol 1) peers | yes | no |
| Pairing | none | required |

Layout B exists because iOS gives a web page the central role only. The
logical roles (bridge / client) are independent of the GATT roles.

## 2. Packets

All integers are big-endian.

```
ver(1) = 2 | type(1) | tid(2) | index(2) | total(2) | data(…)
```

| type | name | meaning |
|---|---|---|
| 0 | DATA | fragment `index` of `total` of message `tid` |
| 1 | ACK | message `tid` received and verified |
| 2 | NACK | `data` = list of missing `index` values (u16 each); empty = resend all |
| 3 | PING | `data` = 4-byte timestamp |
| 4 | PONG | echoes the PING `data` |

`tid` starts at 1 for each direction and wraps 65535 → 1. `tid` 0 is reserved
for `hello`.

Protocol 1 packets (`1 | tid(2) | index(2) | total(2) | data`, plus the binary
ping `FE FD type ts(4) status`) are still understood, see §6.

## 3. Message body

The fragments of one message, joined, are:

```
content_type(1) | content | crc32(4)
```

The CRC-32 (IEEE) covers `content_type` and `content`.

| content_type | content |
|---|---|
| 0 | UTF-8 JSON object |
| 1 | gzip of a UTF-8 JSON object (used from 600 bytes) |
| 2 | bundle: `"bgp2" flags(1) meta_len(4) image_len(4) meta image`; flag bit 0 = `meta` is gzipped |

A bundle carries a JSON object plus one binary image without base64.

## 4. Reliability and order

- The receiver sends ACK when a message is complete and its CRC matches.
- If the last fragment arrives with gaps, or no fragment arrives for 400 ms,
  the receiver sends NACK with the missing indices (at most 8 times).
- A CRC failure is answered once with an empty NACK; a second failure drops
  the message (`message_lost`).
- The sender keeps unacknowledged messages (at most 64). 2.5 s after the last
  fragment left without an ACK it resends the whole message, at most 3 times,
  then reports `send_failed`.
- Duplicates are recognised (last 128 `tid`s) and re-acknowledged, never
  delivered twice.
- Messages are delivered to the application in `tid` order. A gap is held for
  4 s, then skipped (`message_lost`).

## 5. Handshake

The **GATT central speaks first**.

```
central    → hello      {type, protocol: 2, role, app, appVersion, caps[],
                         deviceId, deviceName, maxPacket, nonce, messageId, …}
peripheral → hello_ack  {same fields, auth: "none" | "required", known: bool}
```

- `hello` always travels with `tid` 0 and in packets of `handshakePacket`
  bytes (20 in layout B), because the real MTU is not known yet.
- After the handshake each side sends packets of `min(own maxPacket, peer maxPacket)`.
- A `hello` with a new nonce on an already established link resets the
  peripheral's state for that link. This lets a long-running desktop survive
  a page reload on the phone.
- `caps` tells the other side which optional features exist. The web bridge
  announces `images, web_search, thinking, cancel, partial_delta`; the client
  must not send requests for anything else (for example `containers`).

If `auth` is `none` the link is ready after `hello_ack`.

## 6. Compatibility with 0.2.x (protocol 1)

Only in layout A.

- A v2 central sends its `hello` in protocol 1 framing. A 0.2.x bridge
  answers `{"type":"error", …}` for the unknown type (or stays silent for
  2 s): the central then continues in protocol 1.
- A v2 peripheral without pairing that receives a non-`hello` protocol 1
  message first treats the peer as 0.2.x.

Protocol 1 has no ACK/NACK, no ordering and no pairing; the application
messages are the same.

## 7. Pairing (layout B)

Purpose: the desktop only talks to a phone the user approved. It is **not**
encryption: packets travel in clear over BLE, so someone within radio range
with a sniffer can read them.

First time:

1. `hello_ack` says `auth: "required", known: false`.
2. The desktop shows a 6-digit code; the user types it on the phone.
3. Both sides derive `K = PBKDF2-HMAC-SHA256(code, "airbridge2" ‖ central_nonce ‖ peripheral_nonce, 100000 rounds, 32 bytes)`.
4. `central → auth {method: "code", proof}` with
   `proof = HMAC-SHA256(K, "airbridge2-central" ‖ central_nonce ‖ peripheral_nonce)`.
5. `peripheral → auth_ok {proof}` with the label `airbridge2-peripheral`, or
   `auth_fail {reason, retry}`. Three wrong codes lock the attempt.
6. Both sides store `K` for the other's `deviceId`.

Next times: `known: true`, the central sends `auth {method: "key", proof}`
computed with the stored `K` and the fresh nonces; no code is shown. Nothing
is delivered to either application before the proofs are verified.

## 8. Application messages

Unchanged from 0.2.x (`prompt`, `partial`, `result`, `error`, `status`,
`cancel`, container messages), with one addition: a bridge that announces
`partial_delta` sends streamed text as increments,

```json
{"type": "partial", "messageId": "…", "channel": "answer" | "thought", "seq": 3, "delta": "…"}
```

and the client rebuilds the text. Ordered, loss-free delivery (§4) makes this
safe.

A client that announces the capability `bridge_info` receives, when the link
becomes ready and whenever the settings on the phone change:

```json
{"type": "bridge_info", "messageId": "bridge-info", "provider": "OpenRouter",
 "defaultModel": "~deepseek/deepseek-flash-latest", "models": ["…"]}
```

`models` is a short list (about 40) of identifiers valid in `prompt.model`.
The API key is never part of any message.

## 9. What is verified

| Check | Result |
|---|---|
| Protocol core unit and integration tests, including lossy links, 0.2.x fallback, pairing, impostor, reload (`cargo test`) | pass |
| Real bridge page in Chromium ↔ real desktop client over a simulated lossy link, mocked AI services (`tests/e2e`) | pass |
| Desktop interface driven by a fake phone (`tests/ui`) on Linux, macOS and Windows | pass |
| Text reading, system-wide shortcuts and focus on macOS and Windows (`tests/system`) | pass, see the note |
| Real Bluetooth: macOS desktop 2.1 ↔ iPhone in Bluefy, with a real key | works, confirmed by the user on 2026-12-28 |
| The same with desktop 3.0 | **not run yet** |
| Real Bluetooth: Windows desktop ↔ iPhone | **not run yet** |
| Real Bluetooth: desktop ↔ Android app 0.2.4 | **not run yet** (simulated only) |
| Android app speaking protocol 2 | not implemented: the Android app stays on 0.2.4 / protocol 1 |
