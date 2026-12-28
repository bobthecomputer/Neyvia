//! Byte formats, hand-written so the crate needs nothing from crates.io: indexed PNG (fixed-Huffman deflate with
//! run and row-above matches, which is all a cel-banded sheet needs), base64 and the (value, run) RLE the Luau
//! decoder reads.

use std::fs;
use std::io;
use std::path::Path;

// ---- bit writer, LSB first as deflate wants ----------------------------------------------------------------------
struct Bits {
    out: Vec<u8>,
    acc: u64,
    n: u32,
}

impl Bits {
    fn new() -> Bits {
        Bits { out: Vec::new(), acc: 0, n: 0 }
    }
    fn put(&mut self, v: u32, n: u32) {
        self.acc |= (v as u64) << self.n;
        self.n += n;
        while self.n >= 8 {
            self.out.push(self.acc as u8);
            self.acc >>= 8;
            self.n -= 8;
        }
    }
    // Huffman codes go in most-significant bit first.
    fn huff(&mut self, code: u32, len: u32) {
        let mut r = 0;
        for i in 0..len {
            r |= ((code >> i) & 1) << (len - 1 - i);
        }
        self.put(r, len);
    }
    fn finish(mut self) -> Vec<u8> {
        if self.n > 0 {
            self.out.push(self.acc as u8);
        }
        self.out
    }
}

const LBASE: [u32; 29] = [3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258];
const LEXTRA: [u32; 29] = [0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0];
const DBASE: [u32; 30] = [
    1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537, 2049, 3073, 4097, 6145, 8193, 12289, 16385, 24577,
];
const DEXTRA: [u32; 30] = [0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13];

fn lit(b: &mut Bits, s: u32) {
    match s {
        0..=143 => b.huff(0x30 + s, 8),
        144..=255 => b.huff(0x190 + s - 144, 9),
        256..=279 => b.huff(s - 256, 7),
        _ => b.huff(0xC0 + s - 280, 8),
    }
}

fn copy(b: &mut Bits, len: u32, dist: u32) {
    let mut i = 28;
    while LBASE[i] > len {
        i -= 1;
    }
    lit(b, 257 + i as u32);
    if LEXTRA[i] > 0 {
        b.put(len - LBASE[i], LEXTRA[i]);
    }
    let mut j = 29;
    while DBASE[j] > dist {
        j -= 1;
    }
    b.huff(j as u32, 5);
    if DEXTRA[j] > 0 {
        b.put(dist - DBASE[j], DEXTRA[j]);
    }
}

/// One fixed-Huffman block. Matches are tried at distance 1 (runs) and at `stride` (the row above): flat cel sheets
/// are almost nothing else, so this lands within a few percent of zlib -9 on them at a fraction of the code.
pub fn deflate(data: &[u8], stride: usize) -> Vec<u8> {
    let mut b = Bits::new();
    b.put(1, 1); // final block
    b.put(1, 2); // fixed Huffman
    let n = data.len();
    let mut i = 0;
    while i < n {
        let (mut best, mut bd) = (0usize, 0usize);
        for d in [1usize, stride] {
            if d == 0 || i < d || d > 32768 {
                continue;
            }
            let mut l = 0;
            while l < 258 && i + l < n && data[i + l] == data[i + l - d] {
                l += 1;
            }
            if l > best {
                best = l;
                bd = d;
            }
        }
        if best >= 3 {
            copy(&mut b, best as u32, bd as u32);
            i += best;
        } else {
            lit(&mut b, data[i] as u32);
            i += 1;
        }
    }
    lit(&mut b, 256);
    b.finish()
}

fn adler32(data: &[u8]) -> u32 {
    let (mut a, mut b) = (1u32, 0u32);
    for chunk in data.chunks(5552) {
        for &x in chunk {
            a += x as u32;
            b += a;
        }
        a %= 65521;
        b %= 65521;
    }
    (b << 16) | a
}

fn crc_table() -> [u32; 256] {
    let mut t = [0u32; 256];
    for (i, e) in t.iter_mut().enumerate() {
        let mut c = i as u32;
        for _ in 0..8 {
            c = if c & 1 != 0 { 0xEDB88320 ^ (c >> 1) } else { c >> 1 };
        }
        *e = c;
    }
    t
}

fn crc32(t: &[u32; 256], parts: &[&[u8]]) -> u32 {
    let mut c = 0xFFFF_FFFFu32;
    for p in parts {
        for &x in *p {
            c = t[((c ^ x as u32) & 0xFF) as usize] ^ (c >> 8);
        }
    }
    c ^ 0xFFFF_FFFF
}

fn chunk(out: &mut Vec<u8>, t: &[u32; 256], kind: &[u8; 4], body: &[u8]) {
    out.extend_from_slice(&(body.len() as u32).to_be_bytes());
    out.extend_from_slice(kind);
    out.extend_from_slice(body);
    out.extend_from_slice(&crc32(t, &[kind, body]).to_be_bytes());
}

/// An 8-bit palette PNG with per-entry alpha (tRNS). Returns the bytes written.
pub fn png_indexed(path: &Path, w: usize, h: usize, pix: &[u8], pal: &[[u8; 4]]) -> io::Result<usize> {
    let mut raw = Vec::with_capacity((w + 1) * h);
    for row in pix.chunks(w) {
        raw.push(0);
        raw.extend_from_slice(row);
    }
    let mut z = vec![0x78, 0x01];
    z.extend(deflate(&raw, w + 1));
    z.extend_from_slice(&adler32(&raw).to_be_bytes());
    let t = crc_table();
    let mut out = vec![0x89, b'P', b'N', b'G', 0x0D, 0x0A, 0x1A, 0x0A];
    let mut ihdr = Vec::new();
    ihdr.extend_from_slice(&(w as u32).to_be_bytes());
    ihdr.extend_from_slice(&(h as u32).to_be_bytes());
    ihdr.extend_from_slice(&[8, 3, 0, 0, 0]);
    chunk(&mut out, &t, b"IHDR", &ihdr);
    let plte: Vec<u8> = pal.iter().flat_map(|c| [c[0], c[1], c[2]]).collect();
    chunk(&mut out, &t, b"PLTE", &plte);
    let trns: Vec<u8> = pal.iter().map(|c| c[3]).collect();
    if trns.iter().any(|&a| a != 255) {
        chunk(&mut out, &t, b"tRNS", &trns);
    }
    chunk(&mut out, &t, b"IDAT", &z);
    chunk(&mut out, &t, b"IEND", &[]);
    fs::write(path, &out)?;
    Ok(out.len())
}

// ---- base64 and RLE -----------------------------------------------------------------------------------------------
const B64: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";

pub fn b64_encode(data: &[u8]) -> String {
    let mut s = String::with_capacity(data.len().div_ceil(3) * 4);
    for c in data.chunks(3) {
        let v = (c[0] as u32) << 16 | (*c.get(1).unwrap_or(&0) as u32) << 8 | *c.get(2).unwrap_or(&0) as u32;
        s.push(B64[(v >> 18) as usize & 63] as char);
        s.push(B64[(v >> 12) as usize & 63] as char);
        s.push(if c.len() > 1 { B64[(v >> 6) as usize & 63] as char } else { '=' });
        s.push(if c.len() > 2 { B64[v as usize & 63] as char } else { '=' });
    }
    s
}

pub fn b64_decode(s: &str) -> Result<Vec<u8>, String> {
    let mut map = [255u8; 256];
    for (i, &c) in B64.iter().enumerate() {
        map[c as usize] = i as u8;
    }
    let mut out = Vec::with_capacity(s.len() / 4 * 3);
    let (mut acc, mut n) = (0u32, 0);
    for &c in s.as_bytes() {
        if c == b'=' {
            break;
        }
        let v = map[c as usize];
        if v == 255 {
            return Err(format!("not base64: {:?}", c as char));
        }
        acc = acc << 6 | v as u32;
        n += 6;
        if n >= 8 {
            n -= 8;
            out.push((acc >> n) as u8);
        }
    }
    Ok(out)
}

/// (value, run) byte pairs, runs up to 255.
pub fn rle(flat: &[u8]) -> Vec<u8> {
    let mut out = Vec::new();
    let mut i = 0;
    while i < flat.len() {
        let v = flat[i];
        let mut j = i + 1;
        while j < flat.len() && j - i < 255 && flat[j] == v {
            j += 1;
        }
        out.push(v);
        out.push((j - i) as u8);
        i = j;
    }
    out
}

pub fn unrle(code: &[u8]) -> Result<Vec<u8>, String> {
    if code.len() % 2 != 0 {
        return Err("odd RLE length".into());
    }
    let mut out = Vec::new();
    for p in code.chunks(2) {
        if p[1] == 0 {
            return Err("zero-length run".into());
        }
        out.extend(std::iter::repeat_n(p[0], p[1] as usize));
    }
    Ok(out)
}

/// FNV-1a 64: a stable fingerprint of a sheet, so a receipt says whether two runs drew the same thing.
pub fn fnv64(data: &[u8]) -> u64 {
    let mut h = 0xcbf29ce484222325u64;
    for &b in data {
        h ^= b as u64;
        h = h.wrapping_mul(0x100000001b3);
    }
    h
}
