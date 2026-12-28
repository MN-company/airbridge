//! C ABI for WebAssembly hosts. All calls are single-threaded.
//!
//! Host flow: `ab_alloc` a buffer, copy input, call `ab_new`/`ab_call`, then
//! drain `ab_poll_packet` / `ab_poll_event`; after a poll returns a length
//! >= 0 the bytes are at `ab_out_ptr()` until the next call.

use crate::session::{Config, Event, Session};
use std::cell::RefCell;

pub const OP_LINK_UP: u32 = 1;
pub const OP_RECEIVE: u32 = 2;
pub const OP_SEND_JSON: u32 = 3;
pub const OP_SEND_BUNDLE: u32 = 4;
pub const OP_TICK: u32 = 5;
pub const OP_PING: u32 = 6;
pub const OP_SET_PAIRING_CODE: u32 = 7;
pub const OP_SUBMIT_CODE: u32 = 8;
pub const OP_SET_KEY: u32 = 9;

thread_local! {
    static SESSIONS: RefCell<Vec<Option<Session>>> = const { RefCell::new(Vec::new()) };
    static OUT: RefCell<Vec<u8>> = const { RefCell::new(Vec::new()) };
}

fn set_out(bytes: Vec<u8>) -> i32 {
    let len = bytes.len() as i32;
    OUT.with(|o| *o.borrow_mut() = bytes);
    len
}

unsafe fn input<'a>(ptr: *const u8, len: usize) -> &'a [u8] {
    if ptr.is_null() || len == 0 {
        &[]
    } else {
        std::slice::from_raw_parts(ptr, len)
    }
}

fn with_session<R>(handle: u32, f: impl FnOnce(&mut Session) -> R) -> Option<R> {
    SESSIONS.with(|s| s.borrow_mut().get_mut(handle as usize).and_then(Option::as_mut).map(f))
}

#[no_mangle]
pub extern "C" fn ab_alloc(len: usize) -> *mut u8 {
    let mut buf = Vec::<u8>::with_capacity(len.max(1));
    let ptr = buf.as_mut_ptr();
    std::mem::forget(buf);
    ptr
}

/// # Safety
/// `ptr` must come from `ab_alloc(len)`.
#[no_mangle]
pub unsafe extern "C" fn ab_free(ptr: *mut u8, len: usize) {
    if !ptr.is_null() {
        drop(Vec::from_raw_parts(ptr, 0, len.max(1)));
    }
}

/// Create a session from a JSON config. Returns a handle >= 0, or -1 with
/// the error text available through `ab_out_ptr`/`ab_out_len`.
/// # Safety
/// `ptr..ptr+len` must be readable.
#[no_mangle]
pub unsafe extern "C" fn ab_new(ptr: *const u8, len: usize) -> i32 {
    let text = String::from_utf8_lossy(input(ptr, len)).into_owned();
    match Config::from_json(&text) {
        Ok(cfg) => SESSIONS.with(|s| {
            let mut sessions = s.borrow_mut();
            let session = Some(Session::new(cfg));
            if let Some(free) = sessions.iter().position(Option::is_none) {
                sessions[free] = session;
                free as i32
            } else {
                sessions.push(session);
                (sessions.len() - 1) as i32
            }
        }),
        Err(e) => {
            set_out(e.into_bytes());
            -1
        }
    }
}

#[no_mangle]
pub extern "C" fn ab_drop(handle: u32) {
    SESSIONS.with(|s| {
        if let Some(slot) = s.borrow_mut().get_mut(handle as usize) {
            *slot = None;
        }
    });
}

/// Run one operation. Returns 0 on success, -1 on error (text in the out
/// buffer). `OP_SEND_BUNDLE` input is `meta_len(u32 LE) | meta | image`;
/// `OP_SET_KEY` input is `peer_id \n key_hex`.
/// # Safety
/// `ptr..ptr+len` must be readable.
#[no_mangle]
pub unsafe extern "C" fn ab_call(handle: u32, op: u32, now_ms: f64, ptr: *const u8, len: usize) -> i32 {
    let data = input(ptr, len);
    let now = now_ms.max(0.0) as u64;
    let result = with_session(handle, |s| -> Result<(), String> {
        match op {
            OP_LINK_UP => s.link_up(now, data),
            OP_RECEIVE => s.receive(now, data),
            OP_SEND_JSON => s.send_json(now, data)?,
            OP_SEND_BUNDLE => {
                if data.len() < 4 {
                    return Err("bundle input too short".into());
                }
                let meta_len = u32::from_le_bytes([data[0], data[1], data[2], data[3]]) as usize;
                if data.len() < 4 + meta_len {
                    return Err("bundle input truncated".into());
                }
                s.send_bundle(now, &data[4..4 + meta_len], &data[4 + meta_len..])?
            }
            OP_TICK => s.tick(now),
            OP_PING => s.ping(now),
            OP_SET_PAIRING_CODE => s.set_pairing_code(&String::from_utf8_lossy(data)),
            OP_SUBMIT_CODE => s.submit_code(now, &String::from_utf8_lossy(data))?,
            OP_SET_KEY => {
                let text = String::from_utf8_lossy(data);
                let (peer, key) = text.split_once('\n').unwrap_or((&text, ""));
                s.set_key(peer, key)
            }
            other => return Err(format!("unknown op {other}")),
        }
        Ok(())
    });
    match result {
        Some(Ok(())) => 0,
        Some(Err(e)) => {
            set_out(e.into_bytes());
            -1
        }
        None => {
            set_out(b"unknown session".to_vec());
            -1
        }
    }
}

/// Next packet to transmit: its length, or -1 when the queue is empty.
#[no_mangle]
pub extern "C" fn ab_poll_packet(handle: u32, now_ms: f64) -> i32 {
    match with_session(handle, |s| s.poll_packet(now_ms.max(0.0) as u64)).flatten() {
        Some(p) => set_out(p),
        None => -1,
    }
}

/// Next event, or -1. Layout: `kind(1) | json_len(u32 LE) | json | image`.
/// kind 0 = protocol event, 1 = application message.
#[no_mangle]
pub extern "C" fn ab_poll_event(handle: u32) -> i32 {
    match with_session(handle, |s| s.poll_event()).flatten() {
        Some(Event::Info(text)) => {
            let mut out = vec![0u8];
            out.extend_from_slice(&(text.len() as u32).to_le_bytes());
            out.extend_from_slice(text.as_bytes());
            set_out(out)
        }
        Some(Event::Message { json, image }) => {
            let mut out = vec![1u8];
            out.extend_from_slice(&(json.len() as u32).to_le_bytes());
            out.extend_from_slice(&json);
            if let Some(image) = image {
                out.extend_from_slice(&image);
            }
            set_out(out)
        }
        None => -1,
    }
}

#[no_mangle]
pub extern "C" fn ab_out_ptr() -> *const u8 {
    OUT.with(|o| o.borrow().as_ptr())
}

#[no_mangle]
pub extern "C" fn ab_out_len() -> usize {
    OUT.with(|o| o.borrow().len())
}

/// 0 = handshake pending, 1 = legacy protocol, 2 = protocol v2.
#[no_mangle]
pub extern "C" fn ab_protocol(handle: u32) -> i32 {
    with_session(handle, |s| s.protocol() as i32).unwrap_or(-1)
}

#[no_mangle]
pub extern "C" fn ab_pending_packets(handle: u32) -> i32 {
    with_session(handle, |s| s.pending_packets() as i32).unwrap_or(-1)
}
