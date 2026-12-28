//! Pairing: a 6-digit code bootstraps a long-term key; later links prove
//! possession of that key with HMAC over both nonces.

use hmac::{Hmac, Mac};
use sha2::Sha256;

pub const PBKDF2_ROUNDS: u32 = 100_000;
pub const LABEL_CENTRAL: &[u8] = b"airbridge2-central";
pub const LABEL_PERIPHERAL: &[u8] = b"airbridge2-peripheral";
const SALT_PREFIX: &[u8] = b"airbridge2";

pub fn key_from_code(code: &str, central_nonce: &[u8], peripheral_nonce: &[u8]) -> [u8; 32] {
    let mut salt = Vec::with_capacity(SALT_PREFIX.len() + central_nonce.len() + peripheral_nonce.len());
    salt.extend_from_slice(SALT_PREFIX);
    salt.extend_from_slice(central_nonce);
    salt.extend_from_slice(peripheral_nonce);
    let mut key = [0u8; 32];
    pbkdf2::pbkdf2_hmac::<Sha256>(code.trim().as_bytes(), &salt, PBKDF2_ROUNDS, &mut key);
    key
}

pub fn proof(key: &[u8], label: &[u8], central_nonce: &[u8], peripheral_nonce: &[u8]) -> [u8; 32] {
    let mut mac = <Hmac<Sha256> as Mac>::new_from_slice(key).expect("hmac key");
    mac.update(label);
    mac.update(central_nonce);
    mac.update(peripheral_nonce);
    mac.finalize().into_bytes().into()
}

pub fn ct_eq(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len() && a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y)) == 0
}

pub fn to_hex(bytes: &[u8]) -> String {
    bytes.iter().map(|b| format!("{b:02x}")).collect()
}

pub fn from_hex(text: &str) -> Option<Vec<u8>> {
    let t = text.trim();
    if t.len() % 2 != 0 {
        return None;
    }
    (0..t.len()).step_by(2).map(|i| u8::from_str_radix(t.get(i..i + 2)?, 16).ok()).collect()
}
