//! Sans-IO session: feed it packets and clock ticks, pull packets and events.
//! The host owns Bluetooth, time, randomness and storage.

use crate::frame::{self, Packet};
use crate::secure::{self, Channel, Keys, Offer, Proof, Rng};
use serde_json::{json, Map, Value};
use std::collections::{BTreeMap, HashMap, VecDeque};

pub const PROTOCOL_VERSION: u64 = 2;
const V1_FALLBACK_MS: u64 = 2_000;
const HANDSHAKE_TIMEOUT_MS: u64 = 15_000;
const NACK_IDLE_MS: u64 = 400;
const NACK_MIN_INTERVAL_MS: u64 = 200;
const MAX_NACKS: u8 = 8;
const RESEND_AFTER_MS: u64 = 2_500;
const MAX_RESENDS: u8 = 3;
/// Longer than all the resends of the sender, or a message lost twice would
/// be given up while it is still on its way.
const HOLD_MS: u64 = 12_000;
const MAX_GAP_NACKS: u64 = 8;
const V1_ASSEMBLY_TIMEOUT_MS: u64 = 300_000;
const V2_ASSEMBLY_TIMEOUT_MS: u64 = 60_000;
const MAX_UNACKED: usize = 64;
const DONE_MEMORY: usize = 128;
const V1_GZIP_THRESHOLD: usize = 900;
const V2_GZIP_THRESHOLD: usize = 600;
const MAX_CODE_FAILURES: u8 = 3;
/// After three wrong codes nobody can try again for a while.
const LOCK_MS: u64 = 30_000;
/// 16 bytes of nonce, the rest feeds the key generation.
const NONCE: usize = 16;
const MIN_ENTROPY: usize = NONCE + 32;
/// Announced in `hello`: this side speaks the encrypted link.
const SECURE_VERSION: u64 = 1;
const STEP_OFFER: u8 = 1;
const STEP_ANSWER: u8 = 2;
const STEP_CONFIRM: u8 = 3;
const MAX_TID: u64 = 0xFFFF;
/// A v2-framed `hello` always travels as message 0: it opens a new link, so
/// it must get through even when the peer still holds state from the last one.
const HELLO_TID: u16 = 0;

/// Message ids are the low part of a sequence number that never repeats:
/// 1..65535, then 1 again. The full number is the encryption nonce.
fn tid_of(seq: u64) -> u16 {
    ((seq - 1) % MAX_TID + 1) as u16
}

/// How far `tid` is ahead of `expected`, or `None` if it is an old one.
fn tid_ahead(expected: u64, tid: u16) -> Option<u64> {
    let ahead = (tid as u64 + MAX_TID - tid_of(expected) as u64) % MAX_TID;
    (ahead < MAX_TID / 2).then_some(ahead)
}

#[derive(Debug, Clone, Copy, PartialEq)]
pub enum GattRole {
    Central,
    Peripheral,
}

#[derive(Debug, Clone)]
pub struct Config {
    pub gatt_role: GattRole,
    pub role: String,
    pub app: String,
    pub app_version: String,
    pub caps: Vec<String>,
    pub device_id: String,
    pub device_name: String,
    pub max_packet: usize,
    pub handshake_packet: usize,
    pub allow_v1: bool,
    pub auth_required: bool,
    pub keys: HashMap<String, String>,
    pub extra: Map<String, Value>,
}

impl Config {
    pub fn from_json(text: &str) -> Result<Config, String> {
        let v: Value = serde_json::from_str(text).map_err(|e| format!("config: {e}"))?;
        let s = |k: &str| v.get(k).and_then(Value::as_str).unwrap_or("").to_string();
        let gatt_role = match s("gattRole").as_str() {
            "central" => GattRole::Central,
            "peripheral" => GattRole::Peripheral,
            other => return Err(format!("config: gattRole must be central or peripheral, got '{other}'")),
        };
        let max_packet = v.get("maxPacket").and_then(Value::as_u64).unwrap_or(20) as usize;
        if !(12..=512).contains(&max_packet) {
            return Err("config: maxPacket must be between 12 and 512".into());
        }
        let handshake_packet =
            (v.get("handshakePacket").and_then(Value::as_u64).unwrap_or(max_packet as u64) as usize).clamp(12, max_packet);
        let mut keys = HashMap::new();
        if let Some(obj) = v.get("keys").and_then(Value::as_object) {
            for (k, val) in obj {
                if let Some(hex) = val.as_str() {
                    keys.insert(k.clone(), hex.to_string());
                }
            }
        }
        Ok(Config {
            gatt_role,
            role: s("role"),
            app: s("app"),
            app_version: s("appVersion"),
            caps: v
                .get("caps")
                .and_then(Value::as_array)
                .map(|a| a.iter().filter_map(|c| c.as_str().map(String::from)).collect())
                .unwrap_or_default(),
            device_id: s("deviceId"),
            device_name: s("deviceName"),
            max_packet,
            handshake_packet,
            allow_v1: v.get("allowV1").and_then(Value::as_bool).unwrap_or(false),
            auth_required: v.get("authRequired").and_then(Value::as_bool).unwrap_or(false),
            keys,
            extra: v.get("extra").and_then(Value::as_object).cloned().unwrap_or_default(),
        })
    }
}

#[derive(Debug, Clone, PartialEq)]
pub enum Event {
    /// Protocol event as a JSON object with an "event" field.
    Info(String),
    /// Application message: JSON bytes, plus the attached image for bundles.
    Message { json: Vec<u8>, image: Option<Vec<u8>> },
}

#[derive(Debug, Clone, Copy, PartialEq)]
enum Mode {
    Undecided,
    V1,
    V2,
}

#[derive(Debug, Clone, PartialEq)]
enum State {
    Idle,
    AwaitHelloAck { hello_id: String, started: u64 },
    AwaitCode,
    AwaitAnswer,
    AwaitHello { started: u64 },
    AwaitOffer,
    AwaitConfirm { by_code: bool },
    Ready,
    Failed,
}

struct Outgoing {
    tid: u16,
    packets: Vec<Vec<u8>>,
    queued: usize,
    last_polled: Option<u64>,
    resends: u8,
}

enum TxItem {
    Raw(Vec<u8>),
    Ref(u16, usize),
}

struct Assembly {
    total: u16,
    chunks: Vec<Option<Vec<u8>>>,
    received: usize,
    created: u64,
    last_activity: u64,
    last_nack: u64,
    nacks: u8,
}

impl Assembly {
    fn new(total: u16, now: u64) -> Assembly {
        Assembly {
            total,
            chunks: vec![None; total as usize],
            received: 0,
            created: now,
            last_activity: now,
            last_nack: 0,
            nacks: 0,
        }
    }

    fn add(&mut self, index: u16, data: Vec<u8>, now: u64) {
        let slot = &mut self.chunks[index as usize];
        if slot.is_none() {
            self.received += 1;
        }
        *slot = Some(data);
        self.last_activity = now;
    }

    fn complete(&self) -> bool {
        self.received == self.total as usize
    }

    fn join(&self) -> Vec<u8> {
        self.chunks.iter().flatten().flat_map(|c| c.iter().copied()).collect()
    }

    fn missing(&self, limit: usize) -> Vec<u16> {
        self.chunks
            .iter()
            .enumerate()
            .filter(|(_, c)| c.is_none())
            .map(|(i, _)| i as u16)
            .take(limit)
            .collect()
    }
}

pub struct Session {
    cfg: Config,
    mode: Mode,
    state: State,
    nonce: Vec<u8>,
    peer_nonce: Vec<u8>,
    peer: Value,
    tx_packet: usize,
    pairing_code: Option<String>,
    code_failures: u8,
    locked_until: u64,

    rng: Rng,
    my_hello: Vec<u8>,
    hello_hash: Vec<u8>,
    offer: Option<Offer>,
    keys: Option<Keys>,
    channel: Option<Channel>,
    /// Whether what we send is sealed: from our last clear step onwards.
    sealing: bool,

    ctrl_q: VecDeque<Vec<u8>>,
    data_q: VecDeque<TxItem>,
    unacked: Vec<Outgoing>,
    next_v1_tid: u16,
    next_seq: u64,

    v1_assemblies: HashMap<u16, Assembly>,
    v2_assemblies: HashMap<u16, Assembly>,
    crc_failures: HashMap<u16, u8>,
    done: VecDeque<u16>,
    expected: u64,
    held: BTreeMap<u64, (u64, u8, Vec<u8>)>,
    last_gap_nack: u64,
    hello_assembly: Option<Assembly>,
    links: u32,

    last_ping: Option<u64>,
    events: VecDeque<Event>,
}

impl Session {
    pub fn new(cfg: Config) -> Session {
        let tx_packet = cfg.max_packet;
        Session {
            cfg,
            mode: Mode::Undecided,
            state: State::Idle,
            nonce: Vec::new(),
            peer_nonce: Vec::new(),
            peer: Value::Null,
            tx_packet,
            pairing_code: None,
            code_failures: 0,
            locked_until: 0,
            rng: Rng::new(&[]),
            my_hello: Vec::new(),
            hello_hash: Vec::new(),
            offer: None,
            keys: None,
            channel: None,
            sealing: false,
            ctrl_q: VecDeque::new(),
            data_q: VecDeque::new(),
            unacked: Vec::new(),
            next_v1_tid: 1,
            next_seq: 1,
            v1_assemblies: HashMap::new(),
            v2_assemblies: HashMap::new(),
            crc_failures: HashMap::new(),
            done: VecDeque::new(),
            expected: 1,
            held: BTreeMap::new(),
            last_gap_nack: 0,
            hello_assembly: None,
            links: 0,
            last_ping: None,
            events: VecDeque::new(),
        }
    }

    pub fn is_ready(&self) -> bool {
        self.state == State::Ready
    }

    /// Negotiated protocol version: 0 until the handshake settles.
    pub fn protocol(&self) -> u8 {
        match (self.state == State::Ready, self.mode) {
            (true, Mode::V1) => 1,
            (true, Mode::V2) => 2,
            _ => 0,
        }
    }

    // ── Host commands ──────────────────────────────────────────────────────

    /// Only the link with 0.2.x phones is in clear.
    fn secure(&self) -> bool {
        !self.cfg.allow_v1 || self.cfg.auth_required
    }

    /// The GATT link is usable. `entropy`: 64 fresh random bytes.
    pub fn link_up(&mut self, now: u64, entropy: &[u8]) {
        self.nonce = entropy[..entropy.len().min(NONCE)].to_vec();
        if self.secure() && entropy.len() < MIN_ENTROPY {
            self.fail("weak_randomness");
            return;
        }
        self.rng = Rng::new(entropy);
        let nonce = self.nonce.clone();
        match self.cfg.gatt_role {
            GattRole::Central => {
                let hello_id = format!("hello-{}", secure::to_hex(&nonce[..nonce.len().min(6)]));
                let mut hello = self.identity("hello");
                hello.insert("messageId".into(), json!(hello_id));
                let text = Value::Object(hello).to_string();
                if self.cfg.allow_v1 {
                    self.queue_v1(text.as_bytes(), self.cfg.handshake_packet);
                } else {
                    self.mode = Mode::V2;
                    self.queue_v2_tid(HELLO_TID, frame::CT_JSON, text.as_bytes(), self.cfg.handshake_packet);
                    self.my_hello = text.into_bytes();
                }
                self.state = State::AwaitHelloAck { hello_id, started: now };
            }
            GattRole::Peripheral => self.state = State::AwaitHello { started: now },
        }
    }

    pub fn set_pairing_code(&mut self, code: &str) {
        let code = code.trim();
        let code = (!code.is_empty()).then(|| code.to_string());
        if code != self.pairing_code {
            self.code_failures = 0;
        }
        self.pairing_code = code;
    }

    pub fn set_key(&mut self, peer_id: &str, key_hex: &str) {
        if key_hex.trim().is_empty() {
            self.cfg.keys.remove(peer_id);
        } else {
            self.cfg.keys.insert(peer_id.to_string(), key_hex.trim().to_string());
        }
    }

    /// Central side: the user typed the pairing code shown by the peripheral.
    pub fn submit_code(&mut self, _now: u64, code: &str) -> Result<(), String> {
        if self.state != State::AwaitCode {
            return Err("no pairing code is expected right now".into());
        }
        self.send_offer(Proof::Code(code.trim().to_string()));
        Ok(())
    }

    pub fn send_json(&mut self, _now: u64, text: &[u8]) -> Result<(), String> {
        self.require_ready()?;
        match self.mode {
            Mode::V2 => {
                if text.len() >= V2_GZIP_THRESHOLD {
                    let packed = frame::gzip(text);
                    self.queue_v2(frame::CT_JSON_GZIP, &packed, self.tx_packet);
                } else {
                    self.queue_v2(frame::CT_JSON, text, self.tx_packet);
                }
            }
            _ => {
                if text.len() >= V1_GZIP_THRESHOLD {
                    let mut payload = frame::GZ_PREFIX.to_vec();
                    payload.extend_from_slice(&frame::gzip(text));
                    self.queue_v1(&payload, self.tx_packet);
                } else {
                    self.queue_v1(text, self.tx_packet);
                }
            }
        }
        Ok(())
    }

    pub fn send_bundle(&mut self, _now: u64, metadata: &[u8], image: &[u8]) -> Result<(), String> {
        self.require_ready()?;
        let bundle = frame::encode_bundle(metadata, image);
        match self.mode {
            Mode::V2 => self.queue_v2(frame::CT_BUNDLE, &bundle, self.tx_packet),
            _ => self.queue_v1(&bundle, self.tx_packet),
        }
        Ok(())
    }

    pub fn ping(&mut self, now: u64) {
        self.last_ping = Some(now);
        let ts = (now & 0xFFFF_FFFF) as u32;
        match self.mode {
            Mode::V2 => self.ctrl_q.push_back(frame::encode_v2(frame::T_PING, 0, 0, 0, &ts.to_be_bytes())),
            _ => {
                let mut p = frame::LEGACY_PING_MAGIC.to_vec();
                p.push(frame::LEGACY_PING);
                p.extend_from_slice(&ts.to_be_bytes());
                p.push(0);
                self.ctrl_q.push_back(p);
            }
        }
    }

    /// Next packet to write to the link, control packets first.
    pub fn poll_packet(&mut self, now: u64) -> Option<Vec<u8>> {
        if let Some(p) = self.ctrl_q.pop_front() {
            return Some(p);
        }
        while let Some(item) = self.data_q.pop_front() {
            match item {
                TxItem::Raw(p) => return Some(p),
                TxItem::Ref(tid, idx) => {
                    if let Some(out) = self.unacked.iter_mut().find(|o| o.tid == tid) {
                        out.queued = out.queued.saturating_sub(1);
                        if out.queued == 0 {
                            out.last_polled = Some(now);
                        }
                        return Some(out.packets[idx].clone());
                    }
                }
            }
        }
        None
    }

    pub fn pending_packets(&self) -> usize {
        self.ctrl_q.len() + self.data_q.len()
    }

    pub fn poll_event(&mut self) -> Option<Event> {
        self.events.pop_front()
    }

    pub fn tick(&mut self, now: u64) {
        match self.state.clone() {
            State::AwaitHelloAck { started, .. } => {
                if self.cfg.allow_v1 && now.saturating_sub(started) >= V1_FALLBACK_MS {
                    self.become_ready_v1("no hello_ack");
                } else if now.saturating_sub(started) >= HANDSHAKE_TIMEOUT_MS {
                    self.fail("handshake_timeout");
                }
            }
            _ => {}
        }

        // Receiver: ask again for chunks that never arrived.
        let nack_room = self.tx_packet.saturating_sub(frame::V2_HEADER) / 2;
        let mut lost = Vec::new();
        for (tid, asm) in self.v2_assemblies.iter_mut() {
            if now.saturating_sub(asm.created) > V2_ASSEMBLY_TIMEOUT_MS || asm.nacks >= MAX_NACKS {
                lost.push(*tid);
            } else if !asm.complete() && now.saturating_sub(asm.last_activity) >= NACK_IDLE_MS {
                asm.last_activity = now;
                asm.last_nack = now;
                asm.nacks += 1;
                let data: Vec<u8> = asm.missing(nack_room).iter().flat_map(|i| i.to_be_bytes()).collect();
                self.ctrl_q.push_back(frame::encode_v2(frame::T_NACK, *tid, 0, 0, &data));
            }
        }
        for tid in lost {
            self.v2_assemblies.remove(&tid);
            self.info(json!({"event": "message_lost", "tid": tid, "reason": "incomplete"}));
        }
        self.v1_assemblies.retain(|_, a| now.saturating_sub(a.created) <= V1_ASSEMBLY_TIMEOUT_MS);

        // Sender: resend messages that were never acknowledged.
        let mut failed = Vec::new();
        for out in self.unacked.iter_mut() {
            if let Some(t) = out.last_polled {
                if out.queued == 0 && now.saturating_sub(t) >= RESEND_AFTER_MS {
                    if out.resends >= MAX_RESENDS {
                        failed.push(out.tid);
                    } else {
                        out.resends += 1;
                        out.queued = out.packets.len();
                        out.last_polled = None;
                        for idx in 0..out.packets.len() {
                            self.data_q.push_back(TxItem::Ref(out.tid, idx));
                        }
                    }
                }
            }
        }
        for tid in failed {
            self.drop_outgoing(tid);
            self.info(json!({"event": "send_failed", "tid": tid}));
        }

        // Later messages are here and an earlier one is not, not even in part:
        // ask for it instead of waiting for the sender to notice.
        if let (Some(oldest), Some(newest)) = (self.held.values().map(|(t, _, _)| *t).min(), self.held.keys().next_back().copied()) {
            if now.saturating_sub(oldest.max(self.last_gap_nack)) >= NACK_IDLE_MS {
                self.last_gap_nack = now;
                for seq in self.expected..newest.min(self.expected + MAX_GAP_NACKS) {
                    let tid = tid_of(seq);
                    if !self.held.contains_key(&seq) && !self.v2_assemblies.contains_key(&tid) {
                        self.ctrl_q.push_back(frame::encode_v2(frame::T_NACK, tid, 0, 0, &[]));
                    }
                }
            }
        }

        // Ordered delivery: stop waiting for a message that is not coming.
        // Not during the handshake, where every step is needed.
        if let Some(oldest) = self.held.values().map(|(t, _, _)| *t).min().filter(|_| self.state == State::Ready) {
            if now.saturating_sub(oldest) >= HOLD_MS {
                let expected = self.expected;
                if let Some(next) = self.held.keys().next().copied() {
                    self.info(json!({"event": "message_lost", "from": expected, "to": next - 1, "reason": "skipped"}));
                    self.expected = next;
                    self.drain_held();
                }
            }
        }
    }

    /// A packet arrived from the link.
    pub fn receive(&mut self, now: u64, raw: &[u8]) {
        if raw.len() >= 8 && raw[..2] == frame::LEGACY_PING_MAGIC {
            match raw[2] {
                frame::LEGACY_PING => {
                    let mut p = raw[..8].to_vec();
                    p[2] = frame::LEGACY_PONG;
                    self.ctrl_q.push_back(p);
                }
                frame::LEGACY_PONG => self.on_pong(now),
                _ => {}
            }
            return;
        }
        let Some(packet) = frame::decode(raw) else {
            self.info(json!({"event": "bad_packet", "length": raw.len()}));
            return;
        };
        if packet.version == frame::V1 {
            self.receive_v1(now, packet);
        } else {
            self.receive_v2(now, packet);
        }
    }

    // ── Receive paths ──────────────────────────────────────────────────────

    fn receive_v1(&mut self, now: u64, p: Packet) {
        if self.mode == Mode::V2 && self.state == State::Ready {
            return;
        }
        let asm = self.v1_assemblies.entry(p.tid).or_insert_with(|| Assembly::new(p.total, now));
        if asm.total != p.total {
            self.v1_assemblies.remove(&p.tid);
            return;
        }
        asm.add(p.index, p.data, now);
        if !asm.complete() {
            return;
        }
        let payload = asm.join();
        self.v1_assemblies.remove(&p.tid);

        let decoded = if payload.starts_with(frame::GZ_PREFIX) {
            frame::gunzip(&payload[3..]).map(|j| (j, None))
        } else if frame::is_bundle(&payload) {
            frame::decode_bundle(&payload).map(|(m, i)| (m, Some(i)))
        } else {
            Ok((payload, None))
        };
        match decoded {
            Ok((json, image)) => self.on_message(now, json, image, frame::V1),
            Err(e) => self.info(json!({"event": "bad_message", "error": e})),
        }
    }

    fn receive_v2(&mut self, now: u64, p: Packet) {
        match p.ptype {
            frame::T_PING => self.ctrl_q.push_back(frame::encode_v2(frame::T_PONG, 0, 0, 0, &p.data)),
            frame::T_PONG => self.on_pong(now),
            frame::T_ACK => self.drop_outgoing(p.tid),
            frame::T_NACK => self.on_nack(p),
            _ => self.on_data(now, p),
        }
    }

    fn on_nack(&mut self, p: Packet) {
        let Some(out) = self.unacked.iter_mut().find(|o| o.tid == p.tid) else { return };
        let wanted: Vec<usize> = if p.data.is_empty() {
            (0..out.packets.len()).collect()
        } else {
            p.data
                .chunks_exact(2)
                .map(|c| u16::from_be_bytes([c[0], c[1]]) as usize)
                .filter(|i| *i < out.packets.len())
                .collect()
        };
        out.last_polled = None;
        for idx in wanted {
            out.queued += 1;
            self.data_q.push_back(TxItem::Ref(p.tid, idx));
        }
    }

    /// A v2-framed hello (message 0). A hello with a nonce we have not seen
    /// means the peer opened a new link: forget the old one and start over.
    fn on_hello_packet(&mut self, now: u64, p: Packet) {
        if self.cfg.gatt_role != GattRole::Peripheral {
            return;
        }
        let asm = self.hello_assembly.get_or_insert_with(|| Assembly::new(p.total, now));
        if asm.total != p.total {
            *asm = Assembly::new(p.total, now);
        }
        asm.add(p.index, p.data, now);
        if !asm.complete() {
            return;
        }
        let body = asm.join();
        self.hello_assembly = None;
        let Ok((ct, content)) = frame::unwrap_body(&body) else {
            self.ctrl_q.push_back(frame::encode_v2(frame::T_NACK, HELLO_TID, 0, 0, &[]));
            return;
        };
        let msg: Value = if ct == frame::CT_JSON { serde_json::from_slice(content).unwrap_or(Value::Null) } else { Value::Null };
        let nonce = msg.get("nonce").and_then(Value::as_str).and_then(secure::from_hex).unwrap_or_default();
        if msg.get("type").and_then(Value::as_str) != Some("hello") || nonce.len() < 8 {
            return;
        }
        let ack = frame::encode_v2(frame::T_ACK, HELLO_TID, 0, 0, &[]);
        if nonce == self.peer_nonce {
            self.ctrl_q.push_back(ack); // retransmission of the hello we already answered
            return;
        }
        if !matches!(self.state, State::AwaitHello { .. }) || self.links > 0 {
            self.reset_link(now);
        }
        self.links += 1;
        self.ctrl_q.push_back(ack);
        self.on_hello(&msg, content, frame::V2);
    }

    fn reset_link(&mut self, now: u64) {
        self.nonce = self.rng.draw()[..NONCE].to_vec();
        self.hello_hash.clear();
        self.offer = None;
        self.keys = None;
        self.channel = None;
        self.sealing = false;
        self.mode = Mode::Undecided;
        self.state = State::AwaitHello { started: now };
        self.peer = Value::Null;
        self.peer_nonce.clear();
        self.tx_packet = self.cfg.max_packet;
        self.ctrl_q.clear();
        self.data_q.clear();
        self.unacked.clear();
        self.next_seq = 1;
        self.v1_assemblies.clear();
        self.v2_assemblies.clear();
        self.crc_failures.clear();
        self.done.clear();
        self.expected = 1;
        self.held.clear();
        self.last_ping = None;
        self.info(json!({"event": "link_reset"}));
    }

    fn on_data(&mut self, now: u64, p: Packet) {
        if p.tid == HELLO_TID {
            self.on_hello_packet(now, p);
            return;
        }
        let ack = frame::encode_v2(frame::T_ACK, p.tid, 0, 0, &[]);
        if self.done.contains(&p.tid) {
            if p.index == 0 || p.index + 1 == p.total {
                self.ctrl_q.push_back(ack);
            }
            return;
        }
        let asm = self.v2_assemblies.entry(p.tid).or_insert_with(|| Assembly::new(p.total, now));
        if asm.total != p.total {
            *asm = Assembly::new(p.total, now);
        }
        let last = p.index + 1 == p.total;
        asm.add(p.index, p.data, now);
        if !asm.complete() {
            if last && now.saturating_sub(asm.last_nack) >= NACK_MIN_INTERVAL_MS && asm.nacks < MAX_NACKS {
                asm.last_nack = now;
                asm.nacks += 1;
                let room = self.tx_packet.saturating_sub(frame::V2_HEADER) / 2;
                let data: Vec<u8> = asm.missing(room).iter().flat_map(|i| i.to_be_bytes()).collect();
                self.ctrl_q.push_back(frame::encode_v2(frame::T_NACK, p.tid, 0, 0, &data));
            }
            return;
        }
        let body = asm.join();
        self.v2_assemblies.remove(&p.tid);
        let Some(ahead) = tid_ahead(self.expected, p.tid) else {
            self.ctrl_q.push_back(ack); // an old message again: already dealt with
            return;
        };
        let seq = self.expected + ahead;
        match self.unwrap(seq, &body) {
            Some((ct, content)) => {
                self.ctrl_q.push_back(ack);
                self.mark_done(p.tid);
                self.crc_failures.remove(&p.tid);
                self.deliver_in_order(now, seq, ct, content);
            }
            None => {
                let fails = self.crc_failures.entry(p.tid).or_insert(0);
                *fails += 1;
                if *fails <= 1 {
                    self.ctrl_q.push_back(frame::encode_v2(frame::T_NACK, p.tid, 0, 0, &[]));
                } else {
                    self.crc_failures.remove(&p.tid);
                    self.ctrl_q.push_back(ack);
                    self.mark_done(p.tid);
                    self.info(json!({"event": "message_lost", "tid": p.tid, "reason": "damaged"}));
                }
            }
        }
    }

    fn mark_done(&mut self, tid: u16) {
        self.done.push_back(tid);
        while self.done.len() > DONE_MEMORY {
            self.done.pop_front();
        }
    }

    /// Content of a complete message, if it is intact and allowed.
    fn unwrap(&self, seq: u64, body: &[u8]) -> Option<(u8, Vec<u8>)> {
        let (ct, content) = frame::unwrap_body(body).ok()?;
        match (&self.channel, ct) {
            (Some(channel), frame::CT_SEALED) => channel.open(seq, content),
            // Once the peer is verified nothing in clear is accepted.
            (Some(_), _) if self.state == State::Ready => None,
            _ => Some((ct, content.to_vec())),
        }
    }

    fn deliver_in_order(&mut self, now: u64, seq: u64, ct: u8, content: Vec<u8>) {
        if seq == self.expected {
            self.expected += 1;
            self.deliver_v2(now, ct, content);
            self.drain_held();
        } else {
            self.held.insert(seq, (now, ct, content));
        }
    }

    fn drain_held(&mut self) {
        while let Some((at, ct, content)) = self.held.remove(&self.expected) {
            self.expected += 1;
            self.deliver_v2(at, ct, content);
        }
    }

    fn deliver_v2(&mut self, now: u64, ct: u8, content: Vec<u8>) {
        if ct == frame::CT_HANDSHAKE {
            self.on_handshake(now, &content);
            return;
        }
        let decoded = match ct {
            frame::CT_JSON => Ok((content, None)),
            frame::CT_JSON_GZIP => frame::gunzip(&content).map(|j| (j, None)),
            frame::CT_BUNDLE => frame::decode_bundle(&content).map(|(m, i)| (m, Some(i))),
            other => Err(format!("unknown content type {other}")),
        };
        match decoded {
            Ok((json, image)) => self.on_message(now, json, image, frame::V2),
            Err(e) => self.info(json!({"event": "bad_message", "error": e})),
        }
    }

    // ── Session layer ──────────────────────────────────────────────────────

    fn on_message(&mut self, now: u64, json_bytes: Vec<u8>, image: Option<Vec<u8>>, framing: u8) {
        let parsed: Option<Value> = serde_json::from_slice(&json_bytes).ok();
        let mtype = parsed.as_ref().and_then(|v| v.get("type")).and_then(Value::as_str).unwrap_or("").to_string();

        if self.state == State::Ready {
            if matches!(mtype.as_str(), "hello" | "hello_ack" | "auth_fail") {
                return;
            }
            if self.mode == Mode::V1 && mtype == "pong" {
                self.on_pong(now);
                return;
            }
            self.events.push_back(Event::Message { json: json_bytes, image });
            return;
        }

        let msg = parsed.unwrap_or(Value::Null);
        match self.state.clone() {
            State::AwaitHelloAck { hello_id, .. } => {
                if mtype == "hello_ack" {
                    self.on_hello_ack(&msg, &json_bytes);
                } else if self.cfg.allow_v1
                    && mtype == "error"
                    && msg.get("messageId").and_then(Value::as_str) == Some(hello_id.as_str())
                {
                    self.become_ready_v1("peer does not know hello");
                }
            }
            State::AwaitAnswer | State::AwaitCode if mtype == "auth_fail" => {
                let reason = msg.get("reason").and_then(Value::as_str).unwrap_or("rejected").to_string();
                if msg.get("retry").and_then(Value::as_bool).unwrap_or(false) {
                    self.ask_code(&reason);
                } else {
                    self.fail(&reason);
                }
            }
            State::AwaitHello { .. } => {
                if mtype == "hello" {
                    self.on_hello(&msg, &json_bytes, framing);
                } else if self.cfg.allow_v1 && framing == frame::V1 && !self.cfg.auth_required {
                    self.become_ready_v1("peer sent no hello");
                    self.events.push_back(Event::Message { json: json_bytes, image });
                } else {
                    self.info(json!({"event": "protocol_error", "error": "expected hello", "got": mtype}));
                }
            }
            State::AwaitConfirm { by_code } if mtype == "auth_fail" => {
                self.channel = None;
                self.keys = None;
                if !by_code {
                    self.state = State::AwaitOffer;
                    self.info(json!({"event": "pairing_started", "reason": "bad_key", "peer": self.peer}));
                } else if self.code_failures >= MAX_CODE_FAILURES {
                    self.reject_auth("locked", false);
                    self.lock(now);
                } else {
                    self.state = State::AwaitOffer;
                    self.info(json!({"event": "pairing_attempt_failed", "attemptsLeft": MAX_CODE_FAILURES - self.code_failures}));
                }
            }
            _ => {}
        }
    }

    /// Both hellos, byte for byte: everything after is tied to them.
    fn hash_hellos(&mut self, central: &[u8], peripheral: &[u8]) {
        use sha2::{Digest, Sha256};
        let mut h = Sha256::new();
        for part in [central, peripheral] {
            h.update((part.len() as u64).to_be_bytes());
            h.update(part);
        }
        self.hello_hash = h.finalize().to_vec();
    }

    fn on_hello_ack(&mut self, msg: &Value, raw: &[u8]) {
        self.adopt_peer(msg);
        self.mode = Mode::V2;
        if !self.secure() {
            if msg.get("auth").and_then(Value::as_str) == Some("required") {
                self.fail("pairing_not_supported");
            } else {
                self.become_ready();
            }
            return;
        }
        if msg.get("secure").and_then(Value::as_u64) != Some(SECURE_VERSION) {
            self.fail("peer_too_old");
            return;
        }
        let mine = std::mem::take(&mut self.my_hello);
        self.hash_hellos(&mine, raw);
        let known = msg.get("known").and_then(Value::as_bool).unwrap_or(false);
        match self.stored_key() {
            Some(key) if known => self.send_offer(Proof::Key(key)),
            _ => self.ask_code("first_pairing"),
        }
    }

    fn stored_key(&self) -> Option<Vec<u8>> {
        self.cfg.keys.get(&self.peer_id()).and_then(|k| secure::parse_key(k))
    }

    fn ask_code(&mut self, reason: &str) {
        self.offer = None;
        self.state = State::AwaitCode;
        self.info(json!({"event": "need_code", "reason": reason, "peer": self.peer}));
    }

    fn send_offer(&mut self, proof: Proof) {
        let offer = secure::offer(&mut self.rng, proof, &self.hello_hash);
        self.queue_step(STEP_OFFER, &offer.message);
        self.offer = Some(offer);
        self.state = State::AwaitAnswer;
    }

    fn on_hello(&mut self, msg: &Value, raw: &[u8], framing: u8) {
        self.adopt_peer(msg);
        let known = self.stored_key().is_some();
        let mut ack = self.identity("hello_ack");
        if let Some(id) = msg.get("messageId") {
            ack.insert("messageId".into(), id.clone());
        }
        ack.insert("auth".into(), json!(if self.secure() { "required" } else { "none" }));
        ack.insert("known".into(), json!(known));
        let text = Value::Object(ack).to_string();
        if framing == frame::V1 {
            self.queue_v1(text.as_bytes(), self.cfg.handshake_packet);
        } else {
            self.queue_v2(frame::CT_JSON, text.as_bytes(), self.cfg.handshake_packet);
        }
        self.mode = Mode::V2;
        if !self.secure() {
            self.become_ready();
            return;
        }
        if msg.get("secure").and_then(Value::as_u64) != Some(SECURE_VERSION) {
            self.fail("peer_too_old");
            return;
        }
        self.hash_hellos(raw, text.as_bytes());
        self.state = State::AwaitOffer;
        if !known {
            self.info(json!({"event": "pairing_started", "reason": "unknown_device", "peer": self.peer}));
        }
    }

    fn on_handshake(&mut self, now: u64, content: &[u8]) {
        let Some((step, data)) = content.split_first() else { return };
        match (*step, self.state.clone()) {
            (STEP_OFFER, State::AwaitOffer) => self.on_offer(now, data),
            (STEP_ANSWER, State::AwaitAnswer) => self.on_answer(data),
            (STEP_CONFIRM, State::AwaitConfirm { by_code }) => {
                let Some(keys) = self.keys.take() else { return };
                if secure::ct_eq(data, &keys.central_tag) {
                    self.sealing = true;
                    self.finish_auth(&keys, by_code);
                } else {
                    self.channel = None;
                    self.fail("peer_proof_invalid");
                }
            }
            _ => {}
        }
    }

    fn on_offer(&mut self, now: u64, data: &[u8]) {
        let by_code = data.first() == Some(&1);
        if by_code && now < self.locked_until {
            self.reject_auth("locked", false);
            self.fail("locked");
            return;
        }
        let proof = if by_code { self.pairing_code.clone().map(Proof::Code) } else { self.stored_key().map(Proof::Key) };
        let Some(proof) = proof else {
            let reason = if by_code { "no_code" } else { "unknown_device" };
            self.reject_auth(reason, true);
            self.info(json!({"event": "pairing_started", "reason": reason, "peer": self.peer}));
            return;
        };
        if by_code {
            // Counted before answering: whoever asks can check one code
            // against the answer without ever coming back.
            if self.code_failures >= MAX_CODE_FAILURES {
                self.reject_auth("locked", false);
                self.lock(now);
                return;
            }
            self.code_failures += 1;
        }
        let Some((message, keys)) = secure::answer(&mut self.rng, &proof, &self.hello_hash, data) else {
            self.reject_auth("bad_offer", false);
            self.fail("bad_offer");
            return;
        };
        self.queue_step(STEP_ANSWER, &message);
        self.channel = Some(Channel::new(&keys.peripheral_to_central, &keys.central_to_peripheral));
        self.keys = Some(keys);
        self.state = State::AwaitConfirm { by_code };
    }

    fn on_answer(&mut self, data: &[u8]) {
        let Some(offer) = self.offer.take() else { return };
        let by_code = offer.message[0] == 1;
        match offer.finish(&self.hello_hash, data) {
            Some(keys) => {
                self.queue_step(STEP_CONFIRM, &keys.central_tag);
                self.channel = Some(Channel::new(&keys.central_to_peripheral, &keys.peripheral_to_central));
                self.sealing = true;
                self.finish_auth(&keys, by_code);
            }
            None => {
                let reason = if by_code { "bad_code" } else { "bad_key" };
                self.reject_auth(reason, true);
                self.ask_code(reason);
            }
        }
    }

    fn lock(&mut self, now: u64) {
        self.pairing_code = None;
        self.code_failures = 0;
        self.locked_until = now + LOCK_MS;
        self.fail("locked");
    }

    fn reject_auth(&mut self, reason: &str, retry: bool) {
        let msg = json!({"type": "auth_fail", "reason": reason, "retry": retry});
        self.queue_v2(frame::CT_JSON, msg.to_string().as_bytes(), self.cfg.handshake_packet);
    }

    fn finish_auth(&mut self, keys: &Keys, by_code: bool) {
        self.code_failures = 0;
        if by_code {
            let key = format!("{}{}", secure::KEY_PREFIX, secure::to_hex(&keys.pairing));
            let peer_id = self.peer_id();
            self.cfg.keys.insert(peer_id.clone(), key.clone());
            self.pairing_code = None;
            self.info(json!({"event": "paired", "peerId": peer_id, "key": key, "peer": self.peer}));
        }
        self.become_ready();
    }

    fn adopt_peer(&mut self, msg: &Value) {
        self.peer_nonce = msg.get("nonce").and_then(Value::as_str).and_then(secure::from_hex).unwrap_or_default();
        let mut peer = msg.as_object().cloned().unwrap_or_default();
        for k in ["type", "messageId", "nonce", "auth", "known", "secure"] {
            peer.remove(k);
        }
        self.peer = Value::Object(peer);
        if let Some(theirs) = msg.get("maxPacket").and_then(Value::as_u64) {
            self.tx_packet = self.cfg.max_packet.min(theirs as usize).max(12);
        }
    }

    fn peer_id(&self) -> String {
        self.peer.get("deviceId").and_then(Value::as_str).unwrap_or("").to_string()
    }

    fn identity(&self, mtype: &str) -> Map<String, Value> {
        let mut m = self.cfg.extra.clone();
        m.insert("type".into(), json!(mtype));
        m.insert("protocol".into(), json!(PROTOCOL_VERSION));
        m.insert("role".into(), json!(self.cfg.role));
        m.insert("app".into(), json!(self.cfg.app));
        m.insert("appVersion".into(), json!(self.cfg.app_version));
        m.insert("caps".into(), json!(self.cfg.caps));
        m.insert("deviceId".into(), json!(self.cfg.device_id));
        m.insert("deviceName".into(), json!(self.cfg.device_name));
        m.insert("maxPacket".into(), json!(self.cfg.max_packet));
        m.insert("nonce".into(), json!(secure::to_hex(&self.nonce)));
        if self.secure() {
            m.insert("secure".into(), json!(SECURE_VERSION));
        }
        m
    }

    fn become_ready(&mut self) {
        self.state = State::Ready;
        self.info(json!({"event": "ready", "protocol": 2, "encrypted": self.sealing, "maxPacket": self.tx_packet, "peer": self.peer}));
    }

    fn become_ready_v1(&mut self, why: &str) {
        self.mode = Mode::V1;
        self.state = State::Ready;
        self.tx_packet = self.cfg.max_packet;
        self.info(json!({"event": "ready", "protocol": 1, "encrypted": false, "maxPacket": self.tx_packet, "peer": Value::Null, "reason": why}));
    }

    fn fail(&mut self, reason: &str) {
        self.state = State::Failed;
        self.info(json!({"event": "auth_failed", "reason": reason}));
    }

    fn on_pong(&mut self, now: u64) {
        let rtt = self.last_ping.take().map(|t| now.saturating_sub(t));
        self.info(json!({"event": "pong", "rttMs": rtt}));
    }

    fn require_ready(&self) -> Result<(), String> {
        if self.state == State::Ready {
            Ok(())
        } else {
            Err("session is not ready".into())
        }
    }

    fn info(&mut self, value: Value) {
        self.events.push_back(Event::Info(value.to_string()));
    }

    // ── Transmit queues ────────────────────────────────────────────────────

    fn queue_v1(&mut self, payload: &[u8], packet: usize) {
        let tid = self.next_v1_tid;
        self.next_v1_tid = if tid == 0xFFFF { 1 } else { tid + 1 };
        match frame::split_v1(tid, payload, packet) {
            Ok(packets) => self.data_q.extend(packets.into_iter().map(TxItem::Raw)),
            Err(e) => self.info(json!({"event": "send_failed", "error": e})),
        }
    }

    fn queue_step(&mut self, step: u8, data: &[u8]) {
        let mut content = vec![step];
        content.extend_from_slice(data);
        self.queue_v2(frame::CT_HANDSHAKE, &content, self.tx_packet);
    }

    fn queue_v2(&mut self, content_type: u8, content: &[u8], packet: usize) {
        let seq = self.next_seq;
        self.next_seq += 1;
        match self.channel.as_ref().filter(|_| self.sealing) {
            Some(channel) => {
                let sealed = channel.seal(seq, content_type, content);
                self.queue_v2_tid(tid_of(seq), frame::CT_SEALED, &sealed, packet);
            }
            None => self.queue_v2_tid(tid_of(seq), content_type, content, packet),
        }
    }

    fn queue_v2_tid(&mut self, tid: u16, content_type: u8, content: &[u8], packet: usize) {
        let body = frame::wrap_body(content_type, content);
        match frame::split_v2(tid, &body, packet) {
            Ok(packets) => {
                while self.unacked.len() >= MAX_UNACKED {
                    let old = self.unacked[0].tid;
                    self.drop_outgoing(old);
                    self.info(json!({"event": "send_failed", "tid": old, "error": "too many unacknowledged messages"}));
                }
                for idx in 0..packets.len() {
                    self.data_q.push_back(TxItem::Ref(tid, idx));
                }
                self.unacked.push(Outgoing { tid, queued: packets.len(), packets, last_polled: None, resends: 0 });
            }
            Err(e) => self.info(json!({"event": "send_failed", "tid": tid, "error": e})),
        }
    }

    fn drop_outgoing(&mut self, tid: u16) {
        self.unacked.retain(|o| o.tid != tid);
        self.data_q.retain(|item| !matches!(item, TxItem::Ref(t, _) if *t == tid));
    }
}
