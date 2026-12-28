//! AirBridge Protocol 2.
//!
//! One implementation for every endpoint: the desktop loads the WebAssembly
//! build through wasmtime, the iPhone bridge page loads it in the browser.
//! See `docs/protocol-v2.md` for the wire format.

pub mod auth;
pub mod ffi;
pub mod frame;
pub mod session;

pub use session::{Config, Event, GattRole, Session};
