//! Packet layer: v1 (legacy, 7-byte header) and v2 (8-byte header) codecs.

pub const V1: u8 = 1;
pub const V2: u8 = 2;
pub const V1_HEADER: usize = 7;
pub const V2_HEADER: usize = 8;

pub const T_DATA: u8 = 0;
pub const T_ACK: u8 = 1;
pub const T_NACK: u8 = 2;
pub const T_PING: u8 = 3;
pub const T_PONG: u8 = 4;

/// Content types: first byte of a reassembled v2 message body.
pub const CT_JSON: u8 = 0;
pub const CT_JSON_GZIP: u8 = 1;
pub const CT_BUNDLE: u8 = 2;
/// One step of the key agreement, in clear: `step(1) | data`.
pub const CT_HANDSHAKE: u8 = 3;
/// ChaCha20-Poly1305 of `content_type | content`.
pub const CT_SEALED: u8 = 4;

/// Legacy binary ping/pong: FE FD type ts(4) status.
pub const LEGACY_PING_MAGIC: [u8; 2] = [0xFE, 0xFD];
pub const LEGACY_PING: u8 = 1;
pub const LEGACY_PONG: u8 = 2;

pub const BUNDLE_MAGIC: &[u8; 4] = b"bgp2";
pub const BUNDLE_HEADER: usize = 13;
pub const BUNDLE_FLAG_GZIP_METADATA: u8 = 1;
pub const GZ_PREFIX: &[u8; 3] = b"gz\x01";

#[derive(Debug, Clone, PartialEq)]
pub struct Packet {
    pub version: u8,
    pub ptype: u8,
    pub tid: u16,
    pub index: u16,
    pub total: u16,
    pub data: Vec<u8>,
}

pub fn encode_v2(ptype: u8, tid: u16, index: u16, total: u16, data: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(V2_HEADER + data.len());
    out.push(V2);
    out.push(ptype);
    out.extend_from_slice(&tid.to_be_bytes());
    out.extend_from_slice(&index.to_be_bytes());
    out.extend_from_slice(&total.to_be_bytes());
    out.extend_from_slice(data);
    out
}

pub fn encode_v1(tid: u16, index: u16, total: u16, data: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(V1_HEADER + data.len());
    out.push(V1);
    out.extend_from_slice(&tid.to_be_bytes());
    out.extend_from_slice(&index.to_be_bytes());
    out.extend_from_slice(&total.to_be_bytes());
    out.extend_from_slice(data);
    out
}

fn be16(raw: &[u8], at: usize) -> u16 {
    u16::from_be_bytes([raw[at], raw[at + 1]])
}

/// Decode a v1 or v2 packet. Legacy binary pings are not handled here.
pub fn decode(raw: &[u8]) -> Option<Packet> {
    match raw.first().copied() {
        Some(V1) if raw.len() >= V1_HEADER => {
            let (tid, index, total) = (be16(raw, 1), be16(raw, 3), be16(raw, 5));
            if total == 0 || index >= total {
                return None;
            }
            Some(Packet { version: V1, ptype: T_DATA, tid, index, total, data: raw[V1_HEADER..].to_vec() })
        }
        Some(V2) if raw.len() >= V2_HEADER => {
            let ptype = raw[1];
            let (tid, index, total) = (be16(raw, 2), be16(raw, 4), be16(raw, 6));
            if ptype > T_PONG {
                return None;
            }
            if ptype == T_DATA && (total == 0 || index >= total) {
                return None;
            }
            Some(Packet { version: V2, ptype, tid, index, total, data: raw[V2_HEADER..].to_vec() })
        }
        _ => None,
    }
}

fn split(body: &[u8], chunk: usize) -> Result<Vec<&[u8]>, String> {
    if chunk == 0 {
        return Err("packet size too small".into());
    }
    let chunks: Vec<&[u8]> = if body.is_empty() { vec![&body[0..0]] } else { body.chunks(chunk).collect() };
    if chunks.len() > 0xFFFF {
        return Err("message too large for this protocol".into());
    }
    Ok(chunks)
}

pub fn split_v2(tid: u16, body: &[u8], max_packet: usize) -> Result<Vec<Vec<u8>>, String> {
    let chunks = split(body, max_packet.saturating_sub(V2_HEADER))?;
    let total = chunks.len() as u16;
    Ok(chunks.iter().enumerate().map(|(i, c)| encode_v2(T_DATA, tid, i as u16, total, c)).collect())
}

pub fn split_v1(tid: u16, body: &[u8], max_packet: usize) -> Result<Vec<Vec<u8>>, String> {
    let chunks = split(body, max_packet.saturating_sub(V1_HEADER))?;
    let total = chunks.len() as u16;
    Ok(chunks.iter().enumerate().map(|(i, c)| encode_v1(tid, i as u16, total, c)).collect())
}

/// v2 message body: content_type(1) | content | crc32(4, big-endian, over type+content).
pub fn wrap_body(content_type: u8, content: &[u8]) -> Vec<u8> {
    let mut out = Vec::with_capacity(content.len() + 5);
    out.push(content_type);
    out.extend_from_slice(content);
    let crc = crc32fast::hash(&out);
    out.extend_from_slice(&crc.to_be_bytes());
    out
}

pub fn unwrap_body(body: &[u8]) -> Result<(u8, &[u8]), String> {
    if body.len() < 5 {
        return Err("message body too short".into());
    }
    let (head, tail) = body.split_at(body.len() - 4);
    let expected = u32::from_be_bytes([tail[0], tail[1], tail[2], tail[3]]);
    if crc32fast::hash(head) != expected {
        return Err("crc mismatch".into());
    }
    Ok((head[0], &head[1..]))
}

pub fn gzip(data: &[u8]) -> Vec<u8> {
    use std::io::Write;
    let mut enc = flate2::write::GzEncoder::new(Vec::new(), flate2::Compression::new(6));
    enc.write_all(data).expect("gzip write");
    enc.finish().expect("gzip finish")
}

pub fn gunzip(data: &[u8]) -> Result<Vec<u8>, String> {
    use std::io::Read;
    let mut out = Vec::new();
    flate2::read::GzDecoder::new(data)
        .take(64 * 1024 * 1024)
        .read_to_end(&mut out)
        .map_err(|e| format!("gzip: {e}"))?;
    Ok(out)
}

/// Prompt bundle: "bgp2" flags(1) meta_len(4) image_len(4) meta image.
pub fn encode_bundle(metadata: &[u8], image: &[u8]) -> Vec<u8> {
    let (meta, flags) = if metadata.len() >= 320 {
        (gzip(metadata), BUNDLE_FLAG_GZIP_METADATA)
    } else {
        (metadata.to_vec(), 0)
    };
    let mut out = Vec::with_capacity(BUNDLE_HEADER + meta.len() + image.len());
    out.extend_from_slice(BUNDLE_MAGIC);
    out.push(flags);
    out.extend_from_slice(&(meta.len() as u32).to_be_bytes());
    out.extend_from_slice(&(image.len() as u32).to_be_bytes());
    out.extend_from_slice(&meta);
    out.extend_from_slice(image);
    out
}

pub fn is_bundle(data: &[u8]) -> bool {
    data.len() >= BUNDLE_HEADER && &data[..4] == BUNDLE_MAGIC
}

pub fn decode_bundle(data: &[u8]) -> Result<(Vec<u8>, Vec<u8>), String> {
    if !is_bundle(data) {
        return Err("not a prompt bundle".into());
    }
    let flags = data[4];
    let meta_len = u32::from_be_bytes([data[5], data[6], data[7], data[8]]) as usize;
    let image_len = u32::from_be_bytes([data[9], data[10], data[11], data[12]]) as usize;
    if data.len() != BUNDLE_HEADER + meta_len + image_len {
        return Err("prompt bundle size mismatch".into());
    }
    let meta = &data[BUNDLE_HEADER..BUNDLE_HEADER + meta_len];
    let image = &data[BUNDLE_HEADER + meta_len..];
    let meta = if flags & BUNDLE_FLAG_GZIP_METADATA != 0 { gunzip(meta)? } else { meta.to_vec() };
    Ok((meta, image.to_vec()))
}
