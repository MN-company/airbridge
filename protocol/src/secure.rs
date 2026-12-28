//! End-to-end encryption between the phone and the computer.
//!
//! - Key agreement: Diffie-Hellman on ristretto255 (Curve25519) *and*
//!   ML-KEM-768 (FIPS 203), mixed together. Traffic recorded today stays
//!   closed unless both are broken, a quantum computer included.
//! - First pairing: the Diffie-Hellman part is CPace (draft-irtf-cfrg-cpace),
//!   keyed by the 6-digit code. Someone listening cannot test codes later,
//!   someone in the middle gets one guess per attempt.
//! - Later links: fresh keys every time, authenticated by the pairing key.
//! - Messages: ChaCha20-Poly1305, one key per direction, the message sequence
//!   number as nonce.
//!
//! The host provides the randomness when the link comes up.

use chacha20poly1305::{aead::Aead, ChaCha20Poly1305, KeyInit};
use curve25519_dalek::{
    ristretto::{CompressedRistretto, RistrettoPoint},
    scalar::Scalar,
    traits::IsIdentity,
};
use hkdf::Hkdf;
use hmac::{Hmac, Mac};
use ml_kem::{kem::Decapsulate, ml_kem_768 as kem768, KeyExport};
use sha2::{Digest, Sha256, Sha512};

pub const POINT: usize = 32;
pub const KEM_PUBLIC: usize = 1184;
pub const KEM_CIPHERTEXT: usize = 1088;
pub const TAG: usize = 32;
/// Stored pairing keys carry this prefix. Keys from 2.x and 3.0 do not: they
/// came from the bare 6-digit code and are not good enough for encryption.
pub const KEY_PREFIX: &str = "s1:";
const CPACE_DSI: &[u8] = b"CPaceRistretto255";
const CPACE_DSI_ISK: &[u8] = b"CPaceRistretto255_ISK";
const CHANNEL: &[u8] = b"AirBridge 2 secure";
const SHA512_BLOCK: usize = 128;

pub fn ct_eq(a: &[u8], b: &[u8]) -> bool {
    a.len() == b.len() && std::hint::black_box(a.iter().zip(b).fold(0u8, |acc, (x, y)| acc | (x ^ y))) == 0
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

pub fn parse_key(stored: &str) -> Option<Vec<u8>> {
    from_hex(stored.strip_prefix(KEY_PREFIX)?).filter(|k| k.len() == 32)
}

/// Deterministic generator over the randomness given by the host. The seed
/// moves on after every use, so old outputs cannot be worked out again.
pub struct Rng([u8; 32]);

impl Rng {
    pub fn new(entropy: &[u8]) -> Rng {
        Rng(Sha256::new().chain_update(b"airbridge rng").chain_update(entropy).finalize().into())
    }

    pub fn draw(&mut self) -> [u8; 64] {
        let out = Sha512::new().chain_update(b"out").chain_update(self.0).finalize().into();
        self.0 = Sha256::new().chain_update(b"next").chain_update(self.0).finalize().into();
        out
    }
}

// ── CPace ─────────────────────────────────────────────────────────────────

fn put(out: &mut Vec<u8>, part: &[u8]) {
    let mut n = part.len();
    while n >= 128 {
        out.push((n & 0x7f) as u8 | 0x80);
        n >>= 7;
    }
    out.push(n as u8);
    out.extend_from_slice(part);
}

fn cat(parts: &[&[u8]]) -> Vec<u8> {
    let mut out = Vec::new();
    for part in parts {
        put(&mut out, part);
    }
    out
}

fn generator_string(password: &[u8], ci: &[u8], sid: &[u8]) -> Vec<u8> {
    let used = 1 + cat(&[password]).len() + cat(&[CPACE_DSI]).len();
    let pad = vec![0u8; SHA512_BLOCK.saturating_sub(used)];
    cat(&[CPACE_DSI, password, &pad, ci, sid])
}

fn cpace_generator(password: &[u8], ci: &[u8], sid: &[u8]) -> RistrettoPoint {
    let hash: [u8; 64] = Sha512::digest(generator_string(password, ci, sid)).into();
    RistrettoPoint::from_uniform_bytes(&hash)
}

fn cpace_isk(sid: &[u8], k: &[u8], ya: &[u8], ada: &[u8], yb: &[u8], adb: &[u8]) -> [u8; 64] {
    Sha512::new().chain_update(cat(&[CPACE_DSI_ISK, sid, k])).chain_update(cat(&[ya, ada, yb, adb])).finalize().into()
}

/// Multiply a point received from the peer; refuses invalid and neutral ones.
fn shared_point(secret: &Scalar, theirs: &[u8]) -> Option<[u8; 32]> {
    let point = CompressedRistretto::from_slice(theirs).ok()?.decompress()?;
    let shared = point * secret;
    (!shared.is_identity()).then(|| shared.compress().to_bytes())
}

// ── Handshake ─────────────────────────────────────────────────────────────

/// What proves who is on the other side.
#[derive(Clone)]
pub enum Proof {
    Code(String),
    Key(Vec<u8>),
}

impl Proof {
    fn generator(&self, hello: &[u8]) -> RistrettoPoint {
        match self {
            Proof::Code(code) => cpace_generator(code.trim().as_bytes(), CHANNEL, hello),
            Proof::Key(_) => curve25519_dalek::constants::RISTRETTO_BASEPOINT_POINT,
        }
    }

    pub fn method(&self) -> u8 {
        match self {
            Proof::Code(_) => 1,
            Proof::Key(_) => 2,
        }
    }
}

/// First step, from the central: `method | point | ML-KEM public key`.
pub struct Offer {
    secret: Scalar,
    kem: kem768::DecapsulationKey,
    pub message: Vec<u8>,
    proof: Proof,
}

pub struct Keys {
    pub central_tag: [u8; 32],
    pub peripheral_tag: [u8; 32],
    pub central_to_peripheral: [u8; 32],
    pub peripheral_to_central: [u8; 32],
    /// Remembered by both sides after a pairing with the code.
    pub pairing: [u8; 32],
}

pub fn offer(rng: &mut Rng, proof: Proof, hello: &[u8]) -> Offer {
    let secret = Scalar::from_bytes_mod_order_wide(&rng.draw());
    let kem = kem768::DecapsulationKey::from_seed(rng.draw().into());
    let mut message = vec![proof.method()];
    message.extend_from_slice((proof.generator(hello) * secret).compress().as_bytes());
    message.extend_from_slice(&kem.encapsulation_key().to_bytes());
    Offer { secret, kem, message, proof }
}

/// Second step, from the peripheral: `point | ML-KEM ciphertext | tag`.
pub fn answer(rng: &mut Rng, proof: &Proof, hello: &[u8], offer: &[u8]) -> Option<(Vec<u8>, Keys)> {
    if offer.len() != 1 + POINT + KEM_PUBLIC || offer[0] != proof.method() {
        return None;
    }
    let (their_point, their_kem) = offer[1..].split_at(POINT);
    let public = kem768::EncapsulationKey::new(&their_kem.try_into().ok()?).ok()?;
    let random = rng.draw();
    let (ciphertext, kem_secret) = public.encapsulate_deterministic(&random[..32].try_into().ok()?);
    let secret = Scalar::from_bytes_mod_order_wide(&rng.draw());
    let point = (proof.generator(hello) * secret).compress().to_bytes();
    let shared = shared_point(&secret, their_point)?;
    let mut message = point.to_vec();
    message.extend_from_slice(&ciphertext);
    let keys = derive(proof, hello, offer, &message, &shared, &kem_secret);
    message.extend_from_slice(&keys.peripheral_tag);
    Some((message, keys))
}

impl Offer {
    /// The central reads the answer. `None`: the peer does not know the code
    /// or the key, or someone changed the messages on the way.
    pub fn finish(&self, hello: &[u8], answer: &[u8]) -> Option<Keys> {
        if answer.len() != POINT + KEM_CIPHERTEXT + TAG {
            return None;
        }
        let (body, tag) = answer.split_at(POINT + KEM_CIPHERTEXT);
        let (their_point, ciphertext) = body.split_at(POINT);
        let shared = shared_point(&self.secret, their_point)?;
        let kem_secret = self.kem.decapsulate(&ciphertext.try_into().ok()?);
        let keys = derive(&self.proof, hello, &self.message, body, &shared, &kem_secret);
        ct_eq(tag, &keys.peripheral_tag).then_some(keys)
    }
}

fn derive(proof: &Proof, hello: &[u8], offer: &[u8], answer: &[u8], shared: &[u8], kem_secret: &[u8]) -> Keys {
    let transcript: [u8; 32] = Sha256::digest(cat(&[CHANNEL, hello, offer, answer])).into();
    let material = match proof {
        Proof::Code(_) => {
            let isk = cpace_isk(hello, shared, &offer[1..1 + POINT], b"central", &answer[..POINT], b"peripheral");
            cat(&[&isk, kem_secret, b""])
        }
        Proof::Key(key) => cat(&[shared, kem_secret, key]),
    };
    let hk = Hkdf::<Sha256>::new(Some(&transcript), &material);
    let expand = |label: &[u8]| {
        let mut out = [0u8; 32];
        hk.expand(label, &mut out).expect("32 bytes is a valid length");
        out
    };
    let tag = |label: &[u8]| -> [u8; 32] {
        let mut mac = <Hmac<Sha256> as Mac>::new_from_slice(&expand(label)).expect("hmac key");
        mac.update(&transcript);
        mac.finalize().into_bytes().into()
    };
    Keys {
        central_tag: tag(b"confirm central"),
        peripheral_tag: tag(b"confirm peripheral"),
        central_to_peripheral: expand(b"central to peripheral"),
        peripheral_to_central: expand(b"peripheral to central"),
        pairing: expand(b"pairing key"),
    }
}

// ── Messages ──────────────────────────────────────────────────────────────

pub struct Channel {
    tx: ChaCha20Poly1305,
    rx: ChaCha20Poly1305,
}

fn nonce(seq: u64) -> [u8; 12] {
    let mut out = [0u8; 12];
    out[4..].copy_from_slice(&seq.to_be_bytes());
    out
}

impl Channel {
    pub fn new(tx: &[u8; 32], rx: &[u8; 32]) -> Channel {
        Channel { tx: ChaCha20Poly1305::new(tx.into()), rx: ChaCha20Poly1305::new(rx.into()) }
    }

    pub fn seal(&self, seq: u64, content_type: u8, content: &[u8]) -> Vec<u8> {
        let mut plain = Vec::with_capacity(content.len() + 1);
        plain.push(content_type);
        plain.extend_from_slice(content);
        self.tx.encrypt(&nonce(seq).into(), plain.as_slice()).expect("message fits in memory")
    }

    pub fn open(&self, seq: u64, sealed: &[u8]) -> Option<(u8, Vec<u8>)> {
        let mut plain = self.rx.decrypt(&nonce(seq).into(), sealed).ok()?;
        if plain.is_empty() {
            return None;
        }
        let content_type = plain.remove(0);
        Some((content_type, plain))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn hex(s: &str) -> Vec<u8> {
        from_hex(s).unwrap()
    }

    /// draft-irtf-cfrg-cpace-14, appendix B.3.
    #[test]
    fn cpace_official_vectors() {
        let sid = hex("7e4b4791d6a8ef019b936c79fb7f2c57");
        let ci = b"oc\x0bB_responder\x0bA_initiator";
        assert_eq!(generator_string(b"Password", ci, &sid).len(), 172);
        let g = cpace_generator(b"Password", ci, &sid);
        assert_eq!(to_hex(g.compress().as_bytes()), "a6fc82c3b8968fbb2e06fee81ca858586dea50d248f0c7ca6a18b0902a30b36b");
        let scalar = |s: &str| Scalar::from_bytes_mod_order(hex(s).try_into().unwrap());
        let a = scalar("da3d23700a9e5699258aef94dc060dfda5ebb61f02a5ea77fad53f4ff0976d08");
        let b = scalar("d2316b454718c35362d83d69df6320f38578ed5984651435e2949762d900b80d");
        let (ya, yb) = ((g * a).compress().to_bytes(), (g * b).compress().to_bytes());
        assert_eq!(to_hex(&ya), "d40fb265a7abeaee7939d91a585fe59f7053f982c296ec413c624c669308f87a");
        assert_eq!(to_hex(&yb), "08bcf6e9777a9c313a3db6daa510f2d398403319c2341bd506a92e672eb7e307");
        let k = shared_point(&a, &yb).unwrap();
        assert_eq!(k, shared_point(&b, &ya).unwrap());
        assert_eq!(to_hex(&k), "e22b1ef7788f661478f3cddd4c600774fc0f41e6b711569190ff88fa0e607e09");
        assert_eq!(
            to_hex(&cpace_isk(&sid, &k, &ya, b"ADa", &yb, b"ADb")),
            "4c5469a16b2364c4b944ebc1a79e51d1674ad47db26e8718154f59faebfaa52d\
             8346f30aa58377117eb20d527f2cbc5c76381f7fd372e89df8239f87f2e02ed1"
        );
        assert!(shared_point(&a, &[0u8; 32]).is_none(), "the neutral point is refused");
        assert!(shared_point(&a, &[0xff; 32]).is_none());
    }

    fn run(a: Proof, b: Proof) -> (Option<Keys>, Option<Keys>) {
        let (mut ra, mut rb) = (Rng::new(b"a"), Rng::new(b"b"));
        let first = offer(&mut ra, a, b"hello");
        let Some((reply, kb)) = answer(&mut rb, &b, b"hello", &first.message) else { return (None, None) };
        (first.finish(b"hello", &reply), Some(kb))
    }

    #[test]
    fn both_sides_agree_only_on_the_same_secret() {
        for (a, b) in [
            (Proof::Code("482913".into()), Proof::Code("482913".into())),
            (Proof::Key(vec![7; 32]), Proof::Key(vec![7; 32])),
        ] {
            let (ka, kb) = run(a, b);
            let (ka, kb) = (ka.unwrap(), kb.unwrap());
            assert_eq!(ka.pairing, kb.pairing);
            assert_eq!(ka.central_tag, kb.central_tag);
            assert_ne!(ka.central_to_peripheral, ka.peripheral_to_central);
        }
        assert!(run(Proof::Code("482913".into()), Proof::Code("482914".into())).0.is_none());
        assert!(run(Proof::Key(vec![7; 32]), Proof::Key(vec![8; 32])).0.is_none());
        assert!(run(Proof::Code("482913".into()), Proof::Key(vec![7; 32])).0.is_none());
    }

    #[test]
    fn any_change_on_the_way_is_noticed() {
        let proof = Proof::Code("482913".into());
        let first = offer(&mut Rng::new(b"a"), proof.clone(), b"hello");
        let (reply, _) = answer(&mut Rng::new(b"b"), &proof, b"hello", &first.message).unwrap();
        for at in [0, POINT, POINT + KEM_CIPHERTEXT - 1, reply.len() - 1] {
            let mut bad = reply.clone();
            bad[at] ^= 1;
            assert!(first.finish(b"hello", &bad).is_none(), "byte {at}");
        }
        assert!(first.finish(b"another hello", &reply).is_none());
        // A swapped ML-KEM key in the first message changes the transcript.
        let mut swapped = first.message.clone();
        let other = offer(&mut Rng::new(b"mallory"), proof.clone(), b"hello");
        swapped[1 + POINT..].copy_from_slice(&other.message[1 + POINT..]);
        let (reply, _) = answer(&mut Rng::new(b"b"), &proof, b"hello", &swapped).unwrap();
        assert!(first.finish(b"hello", &reply).is_none());
    }

    #[test]
    fn sealed_messages_open_once_in_their_place() {
        let (k1, k2) = ([1u8; 32], [2u8; 32]);
        let (a, b) = (Channel::new(&k1, &k2), Channel::new(&k2, &k1));
        let sealed = a.seal(5, 0, b"ciao");
        assert_eq!(b.open(5, &sealed), Some((0, b"ciao".to_vec())));
        assert_eq!(b.open(6, &sealed), None);
        assert_eq!(a.open(5, &sealed), None, "not valid in the other direction");
    }

    #[test]
    fn old_pairing_keys_are_not_accepted() {
        assert!(parse_key(&"ab".repeat(32)).is_none());
        assert!(parse_key(&format!("s1:{}", "ab".repeat(32))).is_some());
        assert!(parse_key("s1:ab").is_none());
    }
}
