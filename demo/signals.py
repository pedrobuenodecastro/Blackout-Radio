"""Makes test audio and packets. Used by the tests and the demo."""
import numpy as np

A = 24_000


def alert_tone(sec=8, fs=A):
    t = np.arange(int(fs * sec)) / fs
    a = sum(np.sin(2 * np.pi * f * t) for f in (932.33, 1046.5, 3135.96)) / 3
    b = sum(np.sin(2 * np.pi * f * t) for f in (440.0, 659.26, 3135.96)) / 3
    return np.where((t * 2).astype(int) % 2 == 0, a, b) * 0.8


def same_burst(text, fs=A):
    bits = [(c >> k) & 1 for c in b"\xab" * 16 + text.encode() for k in range(8)]
    n = int(len(bits) * fs / 520.8333333)
    idx = np.minimum((np.arange(n) * 520.8333333 / fs).astype(int), len(bits) - 1)
    f = np.where(np.array(bits)[idx] == 1, 2083.333, 1562.5)
    return np.sin(2 * np.pi * np.cumsum(f) / fs) * 0.8


def same(text, fs=A):
    gap = np.zeros(fs)
    b = same_burst(text, fs)
    return np.concatenate((b, gap, b, gap, b, gap))


def crc(data):
    c = 0xFFFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0x8408 if c & 1 else c >> 1
    return c ^ 0xFFFF


def aprs(src, info, dest="APRS", path=("WIDE1-1",), fs=A):
    def addr(c, last):
        n, _, s = c.partition("-")
        return bytes(ord(x) << 1 for x in n.ljust(6)) + bytes([0x60 | int(s or 0) << 1 | last])
    calls = [dest, src, *path]
    f = b"".join(addr(c, i == len(calls) - 1) for i, c in enumerate(calls)) + b"\x03\xf0" + info.encode()
    f += crc(f).to_bytes(2, "little")
    bits, ones = [], 0
    for by in f:
        for k in range(8):
            b = by >> k & 1
            bits.append(b)
            ones = ones + 1 if b else 0
            if ones == 5:
                bits.append(0)
                ones = 0
    flag = [0, 1, 1, 1, 1, 1, 1, 0]
    bits = flag * 40 + bits + flag * 4
    lvl, out = 1, []
    for b in bits:
        if not b:
            lvl ^= 1
        out.append(lvl)
    n = int(len(out) * fs / 1200)
    idx = np.minimum((np.arange(n) * 1200 / fs).astype(int), len(out) - 1)
    fr = np.where(np.array(out)[idx] == 1, 1200.0, 2200.0)
    return np.sin(2 * np.pi * np.cumsum(fr) / fs) * 0.6
