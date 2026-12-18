"""Pretends to be rtl_tcp with a dongle attached, playing made-up stations.

Lets you try the whole app without an antenna. Every voice says it is a demonstration.
"""
import socket
import struct
import sys
import threading
import time
import wave
from pathlib import Path

import numpy as np
from scipy.signal import firwin, upfirdn

sys.path.insert(0, str(Path(__file__).parent))
import signals as S

FS, A, N = 2_400_000, 24_000, 1200          # 50 ms of audio per step


def speech(name):
    with wave.open(str(Path(__file__).parent / "audio" / f"{name}.wav")) as w:
        x = np.frombuffer(w.readframes(w.getnframes()), "<i2") / 32768
    return x / (np.abs(x).max() + 1e-9) * 0.8


def gap(s):
    return np.zeros(int(A * s))


class Up:
    """Raises the sample rate by r, smoothly across blocks."""
    def __init__(self, r, cutoff, fs):
        self.h = firwin(16 * r + 1, cutoff, fs=fs) * r
        self.r, self.tail = r, np.zeros(16, np.complex64)

    def __call__(self, x):
        b = np.concatenate((self.tail, x))
        self.tail = b[-16:]
        return upfirdn(self.h.astype(np.float32), b, self.r)[16 * self.r:16 * self.r + len(x) * self.r].astype(np.complex64)


class Station:
    def __init__(self, mhz, mode, audio, level, keyed=False):
        self.f, self.mode, self.level, self.keyed = mhz * 1e6, mode, level, keyed
        n = int(np.ceil(len(audio) / N)) * N
        self.a = np.concatenate((audio, np.zeros(n - len(audio)))).astype(np.float32)
        self.on = np.abs(self.a.reshape(-1, N)).max(axis=1) > 0.004
        if keyed:                              # the transmitter stays on through short pauses
            self.on = np.convolve(self.on, np.ones(15), "same") > 0
        self.up1, self.up2 = Up(10, 11_000, 240_000), Up(10, 110_000, FS)
        self.ph = self.mix = 0.0

    def block(self, step, center):
        i = step % len(self.on)
        if self.keyed and not self.on[i]:
            return None
        a = self.up1(self.a[i * N:(i + 1) * N].astype(np.complex64)).real
        if self.mode == "am":
            b = (1 + 0.8 * a) / 1.8
        else:
            dev = {"wfm": 60_000, "nfm": 4000, "frs": 2000}[self.mode]
            p = self.ph + 2 * np.pi * np.cumsum(a) * dev / 240_000
            self.ph = float(p[-1] % (2 * np.pi))
            b = np.exp(1j * p)
        x = self.up2(b.astype(np.complex64))
        w = 2 * np.pi * (self.f - center) / FS
        y = x * np.exp(1j * (self.mix + w * np.arange(len(x)))).astype(np.complex64)
        self.mix = (self.mix + w * len(x)) % (2 * np.pi)
        return y * self.level


def world():
    tone = 0.3 * np.sin(2 * np.pi * 440 * np.arange(A * 6) / A) * np.sin(2 * np.pi * 2 * np.arange(A * 6) / A)
    test = "ZCZC-WXR-RWT-000000+0100-3511705-KXXX/NWS-"
    news = speech("news_fr")
    packets = [S.aprs("N0CALL-9", ":BLN1     :Demonstration: volunteers meet at 15:30"),
               S.aprs("N0CALL-1", "!0000.00N/00000.00W_270/015g022t018h80 demo"),
               S.aprs("N0CALL-7", ">Demonstration: power is on downtown")]
    return [
        Station(101.1, "wfm", np.concatenate((news, gap(1), S.alert_tone(), gap(.5), speech("alert_fr"), gap(2), news, gap(1))), .16),
        Station(91.7, "wfm", np.concatenate((speech("news_en"), gap(1.5))), .14),
        Station(107.7, "wfm", np.concatenate((news, gap(1))), .05),
        Station(88.9, "wfm", tone, .016),
        Station(95.5, "wfm", tone, .04),
        Station(162.425, "nfm", np.concatenate((S.same(test), gap(1), speech("weather_en"), gap(1), speech("weather_en"), gap(1))), .012),
        Station(144.390, "nfm", np.concatenate([np.concatenate((p, gap(4))) for p in packets]), .02, True),
        Station(462.6625, "frs", np.concatenate((gap(9), speech("frs_fr"), gap(8))), .015, True),
        Station(146.910, "nfm", np.concatenate((gap(22), speech("ham_fr"), gap(6))), .03, True),
        Station(27.185, "am", np.concatenate((gap(34), speech("cb_en"), gap(5))), .03, True),
        Station(146.2, "nfm", np.zeros(A * 5), .02),                     # a dead carrier between channels
        Station(0.69, "am", tone, .05), Station(0.80, "am", speech("news_en"), .08), Station(1.03, "am", tone, .02),
        Station(6.07, "am", speech("news_en"), .04), Station(9.58, "am", tone, .03), Station(10.0, "am", tone, .02),
    ]


def session(conn, stations):
    state = dict(center=100e6, direct=0)
    conn.sendall(b"RTL0" + struct.pack(">II", 5, 29))

    def commands():
        buf = b""
        while True:
            try:
                d = conn.recv(256)
            except OSError:
                return
            if not d:
                return
            buf += d
            while len(buf) >= 5:
                c, v = struct.unpack(">BI", buf[:5])
                buf = buf[5:]
                if c == 1:
                    state["center"] = v
                elif c == 9:
                    state["direct"] = v
    threading.Thread(target=commands, daemon=True).start()
    rng = np.random.default_rng()
    n = FS // 20
    noise = (rng.normal(0, .03, n * 4) + 1j * rng.normal(0, .03, n * 4)).astype(np.complex64)
    t0, step0 = time.time(), int(time.time() * 20)
    k = 0
    while True:
        c, hf = state["center"], state["direct"] != 0
        o = int(rng.integers(0, 3 * n))
        x = noise[o:o + n].copy()
        for s in stations:
            if abs(s.f - c) < 1.15e6 and (s.f < 25e6) == hf:
                y = s.block(step0 + k, c)
                if y is not None:
                    x += y
        out = np.clip(x.view(np.float32) * 127.5 + 127.5, 0, 255).astype(np.uint8)
        conn.sendall(out.tobytes())
        k += 1
        late = t0 + k / 20 - time.time()
        if late > 0:
            time.sleep(late)
        elif late < -1:
            t0 = time.time() - k / 20


def main(port):
    stations = world()
    srv = socket.create_server(("127.0.0.1", port))
    while True:
        conn, _ = srv.accept()
        try:
            session(conn, stations)
        except OSError:
            pass
        finally:
            conn.close()


if __name__ == "__main__":
    main(int(sys.argv[1]) if len(sys.argv) > 1 else 12440)
