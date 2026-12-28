// AirBridge Protocol 2 — JavaScript binding for the Rust core (WebAssembly).
// The protocol logic lives in /protocol (Rust); this file only moves bytes.

export const OP = Object.freeze({
  LINK_UP: 1,
  RECEIVE: 2,
  SEND_JSON: 3,
  SEND_BUNDLE: 4,
  TICK: 5,
  PING: 6,
  SET_PAIRING_CODE: 7,
  SUBMIT_CODE: 8,
  SET_KEY: 9,
});

const encoder = new TextEncoder();
const decoder = new TextDecoder();

function toBytes(value) {
  if (value == null) return new Uint8Array(0);
  if (typeof value === "string") return encoder.encode(value);
  if (value instanceof Uint8Array) return value;
  if (ArrayBuffer.isView(value)) return new Uint8Array(value.buffer, value.byteOffset, value.byteLength);
  if (value instanceof ArrayBuffer) return new Uint8Array(value);
  return encoder.encode(JSON.stringify(value));
}

/** Load the protocol core from a URL, bytes or a compiled module. */
export async function loadProtocol(source) {
  let module = source;
  if (!(source instanceof WebAssembly.Module)) {
    let bytes = source;
    if (typeof source === "string" || source instanceof URL) {
      const response = await fetch(source);
      if (!response.ok) throw new Error(`Cannot load protocol core (${response.status})`);
      bytes = await response.arrayBuffer();
    }
    module = await WebAssembly.compile(bytes);
  }
  const instance = await WebAssembly.instantiate(module, {});
  return new Protocol(instance.exports);
}

export class Protocol {
  constructor(exports) {
    this.x = exports;
  }

  _read() {
    const ptr = this.x.ab_out_ptr();
    const len = this.x.ab_out_len();
    return new Uint8Array(this.x.memory.buffer, ptr, len).slice();
  }

  _withInput(bytes, fn) {
    const ptr = this.x.ab_alloc(bytes.length);
    try {
      new Uint8Array(this.x.memory.buffer, ptr, bytes.length).set(bytes);
      return fn(ptr, bytes.length);
    } finally {
      this.x.ab_free(ptr, bytes.length);
    }
  }

  createSession(config) {
    const handle = this._withInput(toBytes(config), (ptr, len) => this.x.ab_new(ptr, len));
    if (handle < 0) throw new Error(decoder.decode(this._read()));
    return new Session(this, handle);
  }
}

export class Session {
  constructor(protocol, handle) {
    this.p = protocol;
    this.handle = handle;
    this.now = () => Date.now();
  }

  _call(op, data) {
    const rc = this.p._withInput(toBytes(data), (ptr, len) => this.p.x.ab_call(this.handle, op, this.now(), ptr, len));
    if (rc !== 0) throw new Error(decoder.decode(this.p._read()));
  }

  /** `entropy`: 64 fresh random bytes, for the keys too. */
  linkUp(entropy) { this._call(OP.LINK_UP, entropy); }
  receive(packet) { this._call(OP.RECEIVE, packet); }
  sendJson(message) { this._call(OP.SEND_JSON, message); }
  sendBundle(metadata, image) {
    const meta = toBytes(metadata);
    const img = toBytes(image);
    const input = new Uint8Array(4 + meta.length + img.length);
    new DataView(input.buffer).setUint32(0, meta.length, true);
    input.set(meta, 4);
    input.set(img, 4 + meta.length);
    this._call(OP.SEND_BUNDLE, input);
  }
  tick() { this._call(OP.TICK, null); }
  ping() { this._call(OP.PING, null); }
  setPairingCode(code) { this._call(OP.SET_PAIRING_CODE, code); }
  submitCode(code) { this._call(OP.SUBMIT_CODE, code); }
  setKey(peerId, keyHex) { this._call(OP.SET_KEY, `${peerId}\n${keyHex || ""}`); }

  /** 0 = handshake pending, 1 = legacy, 2 = protocol v2. */
  get protocol() { return this.p.x.ab_protocol(this.handle); }
  get pendingPackets() { return this.p.x.ab_pending_packets(this.handle); }

  /** Next packet to write to the link, or null. */
  pollPacket() {
    return this.p.x.ab_poll_packet(this.handle, this.now()) < 0 ? null : this.p._read();
  }

  /** Next event: {kind:"event", event, ...} or {kind:"message", message, image}. */
  pollEvent() {
    if (this.p.x.ab_poll_event(this.handle) < 0) return null;
    const out = this.p._read();
    const jsonLen = new DataView(out.buffer).getUint32(1, true);
    const json = JSON.parse(decoder.decode(out.subarray(5, 5 + jsonLen)));
    if (out[0] === 0) return { kind: "event", ...json };
    const image = out.subarray(5 + jsonLen);
    return { kind: "message", message: json, image: image.length ? image : null };
  }

  close() {
    this.p.x.ab_drop(this.handle);
  }
}
