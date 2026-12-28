use airbridge_protocol::{frame, Config, Event, Session};
use serde_json::{json, Value};

fn cfg(v: Value) -> Config {
    Config::from_json(&v.to_string()).unwrap()
}

fn desktop_b() -> Value {
    json!({"gattRole":"peripheral","role":"client","app":"desktop","appVersion":"2.0.0",
           "caps":["images"],"deviceId":"mac-1","deviceName":"Mac","maxPacket":180,
           "handshakePacket":20,"authRequired":true})
}

fn page_b() -> Value {
    json!({"gattRole":"central","role":"bridge","app":"web","appVersion":"2.0.0",
           "caps":["images","web_search"],"deviceId":"iphone-1","deviceName":"iPhone","maxPacket":180,
           "handshakePacket":20})
}

struct Link {
    a: Session,
    b: Session,
    now: u64,
    a_events: Vec<Event>,
    b_events: Vec<Event>,
    /// Decides whether the n-th packet in a direction is dropped.
    drop_ab: Box<dyn FnMut(usize, &[u8]) -> bool>,
    drop_ba: Box<dyn FnMut(usize, &[u8]) -> bool>,
    n_ab: usize,
    n_ba: usize,
}

impl Link {
    fn new(a: Session, b: Session) -> Link {
        Link { a, b, now: 1_000, a_events: vec![], b_events: vec![],
               drop_ab: Box::new(|_, _| false), drop_ba: Box::new(|_, _| false), n_ab: 0, n_ba: 0 }
    }

    fn up(&mut self) {
        self.a.link_up(self.now, &[0xA1; 64]);
        self.b.link_up(self.now, &[0xB2; 64]);
    }

    /// Move packets both ways until quiet, advancing the clock by `step` ms per round.
    fn run(&mut self, rounds: usize, step: u64) {
        for _ in 0..rounds {
            loop {
                let mut moved = false;
                while let Some(p) = self.a.poll_packet(self.now) {
                    moved = true;
                    self.n_ab += 1;
                    if !(self.drop_ab)(self.n_ab, &p) {
                        self.b.receive(self.now, &p);
                    }
                }
                while let Some(p) = self.b.poll_packet(self.now) {
                    moved = true;
                    self.n_ba += 1;
                    if !(self.drop_ba)(self.n_ba, &p) {
                        self.a.receive(self.now, &p);
                    }
                }
                if !moved {
                    break;
                }
            }
            while let Some(e) = self.a.poll_event() {
                self.a_events.push(e);
            }
            while let Some(e) = self.b.poll_event() {
                self.b_events.push(e);
            }
            self.now += step;
            self.a.tick(self.now);
            self.b.tick(self.now);
        }
    }
}

fn infos(events: &[Event], name: &str) -> Vec<Value> {
    events
        .iter()
        .filter_map(|e| match e {
            Event::Info(t) => serde_json::from_str::<Value>(t).ok(),
            _ => None,
        })
        .filter(|v| v["event"] == name)
        .collect()
}

fn messages(events: &[Event]) -> Vec<(Value, Option<Vec<u8>>)> {
    events
        .iter()
        .filter_map(|e| match e {
            Event::Message { json, image } => Some((serde_json::from_slice(json).unwrap(), image.clone())),
            _ => None,
        })
        .collect()
}

/// Pair a page (central, bridge) with a desktop (peripheral, client).
fn paired_link() -> Link {
    let mut link = Link::new(Session::new(cfg(page_b())), Session::new(cfg(desktop_b())));
    link.b.set_pairing_code("482913");
    link.up();
    link.run(3, 50);
    assert_eq!(infos(&link.a_events, "need_code").len(), 1);
    link.a.submit_code(link.now, "482913").unwrap();
    link.run(3, 50);
    assert!(link.a.is_ready() && link.b.is_ready());
    assert_eq!(infos(&link.a_events, "ready")[0]["encrypted"], true);
    assert_eq!(infos(&link.b_events, "ready")[0]["encrypted"], true);
    link
}

#[test]
fn pairing_with_code_then_reconnect_with_key() {
    let link = paired_link();
    let a_paired = infos(&link.a_events, "paired");
    let b_paired = infos(&link.b_events, "paired");
    assert_eq!(a_paired[0]["key"], b_paired[0]["key"]);
    assert_eq!(a_paired[0]["peerId"], "mac-1");
    assert_eq!(b_paired[0]["peerId"], "iphone-1");
    assert_eq!(infos(&link.b_events, "pairing_started").len(), 1);
    let key = a_paired[0]["key"].as_str().unwrap().to_string();

    // New link: both sides remember the key, no code needed.
    let mut page = page_b();
    page["keys"] = json!({"mac-1": key});
    let mut desk = desktop_b();
    desk["keys"] = json!({"iphone-1": key});
    let mut again = Link::new(Session::new(cfg(page)), Session::new(cfg(desk)));
    again.up();
    again.run(3, 50);
    assert!(again.a.is_ready() && again.b.is_ready());
    assert!(infos(&again.a_events, "need_code").is_empty());
    assert_eq!(again.a.protocol(), 2);
    assert_eq!(infos(&again.a_events, "ready")[0]["peer"]["deviceName"], "Mac");
}

#[test]
fn page_reload_reconnects_to_a_long_lived_desktop_session() {
    let mut link = paired_link();
    let key = infos(&link.a_events, "paired")[0]["key"].as_str().unwrap().to_string();
    link.a.send_json(link.now, br#"{"type":"result","messageId":"before","text":"1"}"#).unwrap();
    link.run(3, 50);

    // The page reloads: brand new central session, same desktop session.
    let mut page = page_b();
    page["keys"] = json!({"mac-1": key});
    link.a = Session::new(cfg(page));
    link.a_events.clear();
    link.b_events.clear();
    link.a.link_up(link.now, &[0xC3; 64]);
    link.run(4, 50);
    assert!(link.a.is_ready() && link.b.is_ready());
    assert_eq!(infos(&link.b_events, "link_reset").len(), 1);
    assert_eq!(infos(&link.b_events, "ready").len(), 1);

    link.b.send_json(link.now, br#"{"type":"prompt","messageId":"after","prompt":"hi"}"#).unwrap();
    link.a.send_json(link.now, br#"{"type":"result","messageId":"after","text":"2"}"#).unwrap();
    link.run(3, 50);
    assert_eq!(messages(&link.a_events)[0].0["messageId"], "after");
    assert_eq!(messages(&link.b_events)[0].0["messageId"], "after");
}

#[test]
fn lost_hello_packets_are_recovered() {
    let mut link = Link::new(Session::new(cfg(page_b())), Session::new(cfg(desktop_b())));
    link.b.set_pairing_code("482913");
    link.drop_ab = Box::new(|n, _| n == 1 || n == 4);
    link.drop_ba = Box::new(|n, _| n == 3);
    link.up();
    link.run(60, 100);
    assert_eq!(infos(&link.a_events, "need_code").len(), 1);
    link.a.submit_code(link.now, "482913").unwrap();
    link.run(10, 100);
    assert!(link.a.is_ready() && link.b.is_ready());
}

#[test]
fn nothing_is_delivered_before_authentication() {
    let mut link = Link::new(Session::new(cfg(page_b())), Session::new(cfg(desktop_b())));
    link.b.set_pairing_code("111111");
    link.up();
    link.run(3, 50);
    assert!(link.b.send_json(link.now, br#"{"type":"prompt","prompt":"secret"}"#).is_err());
    assert!(link.a.send_json(link.now, br#"{"type":"result"}"#).is_err());
    assert!(messages(&link.a_events).is_empty() && messages(&link.b_events).is_empty());
}

#[test]
fn wrong_code_three_times_locks_pairing() {
    let mut link = Link::new(Session::new(cfg(page_b())), Session::new(cfg(desktop_b())));
    link.b.set_pairing_code("482913");
    link.up();
    link.run(3, 50);
    for attempt in 0..3 {
        link.a.submit_code(link.now, "000000").unwrap();
        link.run(3, 50);
        assert!(!link.a.is_ready(), "attempt {attempt}");
    }
    assert!(!link.b.is_ready());
    assert_eq!(infos(&link.b_events, "auth_failed")[0]["reason"], "locked");
    assert_eq!(infos(&link.a_events, "auth_failed")[0]["reason"], "locked");
    // Even the right code is refused now.
    assert!(link.a.submit_code(link.now, "482913").is_err());
}

#[test]
fn locked_pairing_refuses_even_the_right_code_for_a_while() {
    let mut link = Link::new(Session::new(cfg(page_b())), Session::new(cfg(desktop_b())));
    link.b.set_pairing_code("482913");
    link.up();
    link.run(3, 50);
    for _ in 0..3 {
        link.a.submit_code(link.now, "000000").unwrap();
        link.run(3, 50);
    }
    let retry = |link: &mut Link, seed: u8| {
        link.a = Session::new(cfg(page_b()));
        link.a.link_up(link.now, &[seed; 64]);
        link.run(3, 50);
        link.b.set_pairing_code("654321");
        link.a.submit_code(link.now, "654321").unwrap();
        link.run(3, 50);
        link.a.is_ready() && link.b.is_ready()
    };
    assert!(!retry(&mut link, 0xC1));
    link.now += 31_000;
    assert!(retry(&mut link, 0xC2));
}

/// Whoever reconnects after every guess, without ever confirming, must not
/// get more than three guesses at the same code.
#[test]
fn reconnecting_does_not_give_more_guesses() {
    let mut link = Link::new(Session::new(cfg(page_b())), Session::new(cfg(desktop_b())));
    link.b.link_up(link.now, &[0xB2; 64]);
    let mut answers = 0;
    for guess in 0..10u8 {
        link.b.set_pairing_code("482913"); // the desktop repeats the same code
        link.a = Session::new(cfg(page_b()));
        link.a.link_up(link.now, &[guess + 1; 64]);
        link.run(2, 50);
        if link.a.submit_code(link.now, "000000").is_err() {
            continue;
        }
        while let Some(p) = link.a.poll_packet(link.now) {
            link.b.receive(link.now, &p);
        }
        while let Some(p) = link.b.poll_packet(link.now) {
            if p[1] == frame::T_DATA && p[5] == 0 && p[4] == 0 && p[8] == frame::CT_HANDSHAKE {
                answers += 1;
            }
        }
    }
    assert_eq!(answers, 3);
}

#[test]
fn impostor_with_wrong_key_falls_back_to_code_and_gets_nothing() {
    let mut page = page_b();
    page["keys"] = json!({"mac-1": format!("s1:{}", "00".repeat(32))});
    let mut desk = desktop_b();
    desk["keys"] = json!({"iphone-1": format!("s1:{}", "11".repeat(32))});
    let mut link = Link::new(Session::new(cfg(page)), Session::new(cfg(desk)));
    link.up();
    link.run(4, 50);
    assert!(!link.a.is_ready() && !link.b.is_ready());
    assert_eq!(infos(&link.a_events, "need_code")[0]["reason"], "bad_key");
    assert_eq!(infos(&link.b_events, "pairing_started")[0]["reason"], "bad_key");
    // The real owner can pair again.
    link.b.set_pairing_code("482913");
    link.a.submit_code(link.now, "482913").unwrap();
    link.run(4, 50);
    assert!(link.a.is_ready() && link.b.is_ready());
}

#[test]
fn keys_from_before_encryption_need_a_new_pairing() {
    let mut page = page_b();
    page["keys"] = json!({"mac-1": "22".repeat(32)});
    let mut desk = desktop_b();
    desk["keys"] = json!({"iphone-1": "22".repeat(32)});
    let mut link = Link::new(Session::new(cfg(page)), Session::new(cfg(desk)));
    link.up();
    link.run(4, 50);
    assert_eq!(infos(&link.a_events, "need_code")[0]["reason"], "first_pairing");
}

#[test]
fn an_older_version_is_refused_not_served_in_clear() {
    // What 3.0 sends: the same hello without "secure".
    let hello = json!({"type":"hello","protocol":2,"deviceId":"old","nonce":"00".repeat(16),"maxPacket":180}).to_string();
    let mut desk = Session::new(cfg(desktop_b()));
    desk.link_up(0, &[1; 64]);
    for p in frame::split_v2(0, &frame::wrap_body(frame::CT_JSON, hello.as_bytes()), 20).unwrap() {
        desk.receive(0, &p);
    }
    let mut events = vec![];
    while let Some(e) = desk.poll_event() {
        events.push(e);
    }
    assert_eq!(infos(&events, "auth_failed")[0]["reason"], "peer_too_old");
    assert!(desk.send_json(0, b"{}").is_err());
}

#[test]
fn weak_randomness_is_refused() {
    let mut desk = Session::new(cfg(desktop_b()));
    desk.link_up(0, &[1; 16]);
    assert!(matches!(desk.poll_event(), Some(Event::Info(t)) if t.contains("weak_randomness")));
}

/// Everything an eavesdropper sees after the handshake must be unreadable,
/// and nothing they inject may reach the application.
#[test]
fn the_link_is_sealed_and_refuses_injected_messages() {
    let mut link = paired_link();
    let secret = "domanda-segretissima";
    link.b.send_json(link.now, json!({"type":"prompt","messageId":"s","prompt":secret}).to_string().as_bytes()).unwrap();
    let mut air = vec![];
    while let Some(p) = link.b.poll_packet(link.now) {
        air.extend_from_slice(&p[8..]);
        link.a.receive(link.now, &p);
    }
    assert!(!air.windows(6).any(|w| secret.as_bytes().windows(6).any(|s| s == w)));
    link.run(3, 50);
    assert_eq!(messages(&link.a_events)[0].0["prompt"], secret);

    // In clear, sealed with rubbish, or replayed at another position.
    let tid = 60;
    for (n, body) in [
        frame::wrap_body(frame::CT_JSON, br#"{"type":"result","messageId":"s","text":"falso"}"#),
        frame::wrap_body(frame::CT_SEALED, &[7; 40]),
        air.clone(),
    ].into_iter().enumerate() {
        for p in frame::split_v2(tid + n as u16, &body, 180).unwrap() {
            link.b.receive(link.now, &p);
        }
    }
    link.run(3, 50);
    assert!(messages(&link.b_events).is_empty());
}

#[test]
fn message_numbers_go_round_without_reusing_a_nonce() {
    let mut link = paired_link();
    for i in 0..66_000u32 {
        link.b.send_json(link.now, format!("{{\"n\":{i}}}").as_bytes()).unwrap();
        while let Some(p) = link.b.poll_packet(link.now) {
            link.a.receive(link.now, &p);
        }
        while let Some(p) = link.a.poll_packet(link.now) {
            link.b.receive(link.now, &p);
        }
        while let Some(e) = link.a.poll_event() {
            link.a_events.push(e);
        }
    }
    let got = messages(&link.a_events);
    assert_eq!(got.len(), 66_000);
    assert_eq!(got.last().unwrap().0["n"], 65_999);
}

#[test]
fn large_message_survives_packet_loss() {
    let mut link = paired_link();
    // Drop every 7th data packet desktop -> page, on first transmission only.
    link.drop_ba = Box::new(|n, p| p[1] == frame::T_DATA && n % 7 == 0);
    let image: Vec<u8> = (0..40_000u32).map(|i| (i * 31 % 251) as u8).collect();
    let meta = json!({"type":"prompt","messageId":"m1","prompt":"what is this?","imageMimeType":"image/png"});
    link.b.send_bundle(link.now, meta.to_string().as_bytes(), &image).unwrap();
    link.run(40, 100);
    let got = messages(&link.a_events);
    assert_eq!(got.len(), 1);
    assert_eq!(got[0].0["messageId"], "m1");
    assert_eq!(got[0].1.as_deref(), Some(image.as_slice()));
}

#[test]
fn lost_single_packet_messages_are_resent_and_stay_in_order() {
    let mut link = paired_link();
    let start = link.n_ab;
    // Lose the 2nd and 5th streamed partial entirely (first transmission).
    link.drop_ab = Box::new(move |n, p| p[1] == frame::T_DATA && (n == start + 2 || n == start + 5));
    for i in 0..8 {
        let msg = json!({"type":"partial","messageId":"m1","seq":i,"text":format!("chunk {i} ")});
        link.a.send_json(link.now, msg.to_string().as_bytes()).unwrap();
    }
    link.run(60, 100);
    let seqs: Vec<u64> = messages(&link.b_events).iter().map(|(m, _)| m["seq"].as_u64().unwrap()).collect();
    assert_eq!(seqs, (0..8).collect::<Vec<u64>>());
}

/// The same message lost three times in a row still arrives, and quickly.
#[test]
fn a_message_lost_again_and_again_leaves_no_hole() {
    let mut link = paired_link();
    let mut lost = 0;
    link.drop_ab = Box::new(move |_, p| {
        let hit = p[1] == frame::T_DATA && p[2..4] == [0, 4] && lost < 3;
        lost += hit as u32;
        hit
    });
    for i in 0..8 {
        link.a.send_json(link.now, json!({"type":"partial","seq":i}).to_string().as_bytes()).unwrap();
    }
    link.run(20, 100); // two seconds
    let seqs: Vec<u64> = messages(&link.b_events).iter().map(|(m, _)| m["seq"].as_u64().unwrap()).collect();
    assert_eq!(seqs, (0..8).collect::<Vec<u64>>());
    assert!(infos(&link.b_events, "message_lost").is_empty());
}

#[test]
fn lost_ack_does_not_duplicate_delivery() {
    let mut link = paired_link();
    let mut dropped = false;
    link.drop_ba = Box::new(move |_, p| {
        if p[1] == frame::T_ACK && !dropped {
            dropped = true;
            return true;
        }
        false
    });
    link.a.send_json(link.now, br#"{"type":"result","messageId":"m1","text":"done"}"#).unwrap();
    link.run(60, 100);
    assert_eq!(messages(&link.b_events).len(), 1);
    assert!(infos(&link.a_events, "send_failed").is_empty());
}

#[test]
fn corrupted_message_is_requested_again() {
    let mut link = paired_link();
    let mut corrupted = false;
    let mut link_drop = move |p: &mut Vec<u8>| {
        if p[1] == frame::T_DATA && !corrupted {
            corrupted = true;
            let last = p.len() - 1;
            p[last] ^= 0xFF;
        }
    };
    let text = json!({"type":"result","messageId":"m9","text":"x".repeat(50)}).to_string();
    link.a.send_json(link.now, text.as_bytes()).unwrap();
    // Deliver by hand so we can flip a bit in the first data packet.
    for _ in 0..20 {
        while let Some(mut p) = link.a.poll_packet(link.now) {
            link_drop(&mut p);
            link.b.receive(link.now, &p);
        }
        while let Some(p) = link.b.poll_packet(link.now) {
            link.a.receive(link.now, &p);
        }
        link.now += 100;
        link.a.tick(link.now);
        link.b.tick(link.now);
    }
    while let Some(e) = link.b.poll_event() {
        link.b_events.push(e);
    }
    let got = messages(&link.b_events);
    assert_eq!(got.len(), 1);
    assert_eq!(got[0].0["messageId"], "m9");
}

#[test]
fn gzip_roundtrip_for_long_json() {
    let mut link = paired_link();
    let text = json!({"type":"result","messageId":"m2","text":"lorem ipsum ".repeat(400)}).to_string();
    link.a.send_json(link.now, text.as_bytes()).unwrap();
    let packets_before = link.n_ab;
    link.run(5, 50);
    assert_eq!(messages(&link.b_events)[0].0["text"].as_str().unwrap().len(), 4800);
    assert!(link.n_ab - packets_before < 6, "long text should travel compressed");
}

// ── Compatibility with 0.2.x (protocol 1) ─────────────────────────────────

fn desktop_a() -> Value {
    json!({"gattRole":"central","role":"client","app":"desktop","appVersion":"2.0.0",
           "caps":[],"deviceId":"mac-1","deviceName":"Mac","maxPacket":180,"allowV1":true})
}

/// Minimal stand-in for the 0.2.4 Android bridge: v1 frames only, unknown
/// request types answered with an error carrying the same messageId.
struct LegacyAndroid {
    chunks: std::collections::HashMap<u16, Vec<Option<Vec<u8>>>>,
    out: Vec<Vec<u8>>,
    seen: Vec<Value>,
    tid: u16,
}

impl LegacyAndroid {
    fn receive(&mut self, raw: &[u8]) {
        if raw[..2] == [0xFE, 0xFD] {
            let mut pong = raw.to_vec();
            pong[2] = 2;
            self.out.push(pong);
            return;
        }
        if raw[0] != 1 {
            return; // 0.2.4 ignores frames with an unknown version byte
        }
        let p = frame::decode(raw).unwrap();
        let slots = self.chunks.entry(p.tid).or_insert_with(|| vec![None; p.total as usize]);
        slots[p.index as usize] = Some(p.data);
        if slots.iter().any(Option::is_none) {
            return;
        }
        let payload: Vec<u8> = self.chunks.remove(&p.tid).unwrap().into_iter().flatten().flatten().collect();
        let json_bytes = if payload.starts_with(b"gz\x01") {
            frame::gunzip(&payload[3..]).unwrap()
        } else if frame::is_bundle(&payload) {
            frame::decode_bundle(&payload).unwrap().0
        } else {
            payload
        };
        let msg: Value = serde_json::from_slice(&json_bytes).unwrap();
        let reply = match msg["type"].as_str().unwrap() {
            "prompt" => json!({"type":"result","messageId":msg["messageId"],"text":"legacy answer"}),
            other => json!({"type":"error","messageId":msg["messageId"],"error":format!("Unsupported request type: {other}")}),
        };
        self.seen.push(msg);
        self.tid += 1;
        self.out.extend(frame::split_v1(self.tid, reply.to_string().as_bytes(), 20).unwrap());
    }
}

fn pump_legacy(desktop: &mut Session, phone: &mut LegacyAndroid, now: &mut u64, events: &mut Vec<Event>) {
    for _ in 0..10 {
        while let Some(p) = desktop.poll_packet(*now) {
            phone.receive(&p);
        }
        for p in std::mem::take(&mut phone.out) {
            desktop.receive(*now, &p);
        }
        while let Some(e) = desktop.poll_event() {
            events.push(e);
        }
        *now += 100;
        desktop.tick(*now);
    }
}

#[test]
fn desktop_v2_falls_back_to_v1_with_android_0_2_4() {
    let mut desktop = Session::new(cfg(desktop_a()));
    let mut phone = LegacyAndroid { chunks: Default::default(), out: vec![], seen: vec![], tid: 0 };
    let (mut now, mut events) = (1_000u64, vec![]);
    desktop.link_up(now, &[7; 64]);
    pump_legacy(&mut desktop, &mut phone, &mut now, &mut events);
    assert_eq!(desktop.protocol(), 1);
    assert_eq!(infos(&events, "ready")[0]["protocol"], 1);

    let prompt = json!({"type":"prompt","messageId":"p1","prompt":"ciao ".repeat(300)});
    desktop.send_json(now, prompt.to_string().as_bytes()).unwrap();
    desktop.send_bundle(now, br#"{"type":"prompt","messageId":"p2","prompt":"img"}"#, &[1, 2, 3]).unwrap();
    desktop.ping(now);
    pump_legacy(&mut desktop, &mut phone, &mut now, &mut events);
    let got = messages(&events);
    assert_eq!(got.len(), 2);
    assert_eq!(got[0].0["text"], "legacy answer");
    assert_eq!(phone.seen[1]["prompt"].as_str().unwrap().len(), 1500);
    assert_eq!(infos(&events, "pong").len(), 1);
}

#[test]
fn desktop_v2_falls_back_to_v1_when_hello_gets_no_answer() {
    let mut desktop = Session::new(cfg(desktop_a()));
    desktop.link_up(0, &[7; 64]);
    while desktop.poll_packet(0).is_some() {}
    desktop.tick(1_999);
    assert_eq!(desktop.protocol(), 0);
    desktop.tick(2_000);
    assert_eq!(desktop.protocol(), 1);
}

#[test]
fn v2_peripheral_serves_a_0_2_x_desktop_in_v1() {
    let mut phone = Session::new(cfg(json!({"gattRole":"peripheral","role":"bridge","app":"android",
        "appVersion":"2.0.0","deviceId":"droid","deviceName":"Pixel","maxPacket":180,"allowV1":true})));
    phone.link_up(0, &[9; 64]);
    for p in frame::split_v1(1, br#"{"type":"prompt","messageId":"old","prompt":"hi"}"#, 20).unwrap() {
        phone.receive(10, &p);
    }
    assert_eq!(phone.protocol(), 1);
    let mut got = vec![];
    while let Some(e) = phone.poll_event() {
        got.push(e);
    }
    assert_eq!(messages(&got)[0].0["messageId"], "old");
    phone.send_json(20, br#"{"type":"result","messageId":"old","text":"ok"}"#).unwrap();
    assert_eq!(phone.poll_packet(20).unwrap()[0], 1);
}

#[test]
fn v2_to_v2_over_topology_a_upgrades_after_v1_framed_hello() {
    let phone = Session::new(cfg(json!({"gattRole":"peripheral","role":"bridge","app":"android",
        "appVersion":"2.0.0","deviceId":"droid","deviceName":"Pixel","maxPacket":100,"allowV1":true})));
    let mut link = Link::new(Session::new(cfg(desktop_a())), phone);
    link.up();
    link.run(3, 50);
    assert_eq!((link.a.protocol(), link.b.protocol()), (2, 2));
    assert_eq!(infos(&link.a_events, "ready")[0]["maxPacket"], 100);
    link.a.send_json(link.now, br#"{"type":"prompt","messageId":"n1","prompt":"hi"}"#).unwrap();
    link.run(3, 50);
    assert_eq!(messages(&link.b_events)[0].0["messageId"], "n1");
}

#[test]
fn packet_codec_vectors() {
    assert_eq!(frame::encode_v2(frame::T_DATA, 0x0102, 3, 4, b"hi"), [2, 0, 1, 2, 0, 3, 0, 4, b'h', b'i']);
    let body = frame::wrap_body(frame::CT_JSON, b"{}");
    assert_eq!(body, [0, b'{', b'}', 29, 62, 116, 174]);
    assert!(frame::unwrap_body(&body).is_ok());
    let mut bad = body.clone();
    bad[1] ^= 1;
    assert!(frame::unwrap_body(&bad).is_err());
    assert!(frame::decode(&[2, 9, 0, 0, 0, 0, 0, 0]).is_none());
    assert!(frame::decode(&[3, 0, 0, 0, 0, 0, 0, 1]).is_none());
}
