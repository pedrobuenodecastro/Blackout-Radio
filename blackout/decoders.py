"""Alert and message decoders. All of them eat 24 kHz audio straight from the demodulator."""
import collections
import re
import time

import numpy as np

from .dsp import AUDIO


# -- Canadian alert tone ----------------------------------------------------
class AlertTone:
    """Canadian Alerting Attention Signal: two three-tone chords, half a second each, for 8 s."""
    A, B = (932.33, 1046.5, 3135.96), (440.0, 659.26, 3135.96)
    N = AUDIO // 10

    def __init__(self):
        t = np.arange(self.N) / AUDIO
        w = np.hanning(self.N)
        self.ka = [np.exp(-2j * np.pi * f * t) * w for f in self.A]
        self.kb = [np.exp(-2j * np.pi * f * t) * w for f in self.B]
        self.buf = np.zeros(0)
        self.hist = collections.deque(maxlen=35)
        self.quiet_until = 0.0
        self.clock = 0.0

    def feed(self, a):
        """True once per alert."""
        hit = False
        self.buf = np.concatenate((self.buf, a))
        while len(self.buf) >= self.N:
            x, self.buf = self.buf[:self.N], self.buf[self.N:]
            self.clock += 0.1
            e = float((x ** 2).sum()) * self.N * 0.1875 + 1e-9   # what a pure tone in a Hann window would give
            pa = [abs((x * k).sum()) ** 2 for k in self.ka]
            pb = [abs((x * k).sum()) ** 2 for k in self.kb]
            # share of the frame's energy that sits in the chord, and no note missing
            s = "-"
            if float(np.abs(x).max()) > 0.01:
                if sum(pa) / e > 0.45 and min(pa[:2]) > 0.08 * max(pa):
                    s = "A"
                elif sum(pb) / e > 0.45 and min(pb[:2]) > 0.08 * max(pb):
                    s = "B"
            self.hist.append(s)
            if self.clock > self.quiet_until:
                runs = re.findall(r"A{3,7}|B{3,7}", "".join(self.hist).replace("A-B", "AB").replace("B-A", "BA"))
                flips = sum(1 for p, q in zip(runs, runs[1:]) if p[0] != q[0])
                if flips >= 4:
                    hit = True
                    self.quiet_until = self.clock + 20
                    self.hist.clear()
        return hit


# -- US coded warnings (SAME) -----------------------------------------------
EVENTS = {
    "ADR": "Administrative message", "AVA": "Avalanche watch", "AVW": "Avalanche warning",
    "BLU": "Blue alert", "BZW": "Blizzard warning", "CAE": "Child abduction emergency",
    "CDW": "Civil danger warning", "CEM": "Civil emergency message", "CFA": "Coastal flood watch",
    "CFW": "Coastal flood warning", "DMO": "Demonstration", "DSW": "Dust storm warning",
    "EAN": "National emergency", "EQW": "Earthquake warning", "EVI": "Evacuation immediate",
    "EWW": "Extreme wind warning", "FFA": "Flash flood watch", "FFW": "Flash flood warning",
    "FLA": "Flood watch", "FLW": "Flood warning", "FRW": "Fire warning", "HMW": "Hazardous materials warning",
    "HUA": "Hurricane watch", "HUW": "Hurricane warning", "HWA": "High wind watch", "HWW": "High wind warning",
    "LAE": "Local area emergency", "LEW": "Law enforcement warning", "NIC": "National information center",
    "NPT": "National test", "NUW": "Nuclear power plant warning", "RHW": "Radiological hazard warning",
    "RMT": "Required monthly test", "RWT": "Required weekly test", "SMW": "Special marine warning",
    "SPS": "Special weather statement", "SPW": "Shelter in place warning", "SQW": "Snow squall warning",
    "SVA": "Severe thunderstorm watch", "SVR": "Severe thunderstorm warning", "SVS": "Severe weather statement",
    "TOA": "Tornado watch", "TOE": "911 telephone outage emergency", "TOR": "Tornado warning",
    "TRA": "Tropical storm watch", "TRW": "Tropical storm warning", "VOW": "Volcano warning",
    "WSA": "Winter storm watch", "WSW": "Winter storm warning",
}
TESTS = {"RWT", "RMT", "NPT", "DMO", "ADR"}
STATES = {"09": "Connecticut", "23": "Maine", "25": "Massachusetts", "33": "New Hampshire", "36": "New York",
          "42": "Pennsylvania", "44": "Rhode Island", "50": "Vermont", "00": "United States"}
COUNTIES = {"50005": "Caledonia VT", "50007": "Chittenden VT", "50009": "Essex VT", "50011": "Franklin VT",
            "50013": "Grand Isle VT", "50015": "Lamoille VT", "50019": "Orleans VT", "50023": "Washington VT",
            "50001": "Addison VT", "50017": "Orange VT", "50021": "Rutland VT", "50027": "Windsor VT",
            "33007": "Coos NH", "33009": "Grafton NH", "36019": "Clinton NY", "36031": "Essex NY",
            "36033": "Franklin NY", "23007": "Franklin ME", "23017": "Oxford ME", "23025": "Somerset ME"}
HEADER = re.compile(r"ZCZC-([A-Z]{3})-([A-Z]{3})-((?:\d{6}-?){1,31})\+(\d{4})-(\d{7})-([^-]{3,8})-?")


def parse_same(text):
    m = HEADER.search(text)
    if not m:
        return None
    _, ev, places, dur, _, _ = m.groups()
    names, other = [], {}
    for p in re.findall(r"\d{6}", places):
        code = p[1:]
        if code in COUNTIES:
            names.append(COUNTIES[code])
        else:
            st = STATES.get(code[:2], "another state")
            other[st] = other.get(st, 0) + 1
    names += [st if st == "United States" else f"{n} other area{'s' if n > 1 else ''} in {st}" for st, n in other.items()]
    return dict(code=ev, title=EVENTS.get(ev, f"Warning type {ev}"), where=", ".join(names),
                hours=f"{int(dur[:2])} h {dur[2:]} min" if dur[:2] != "00" else f"{int(dur[2:])} min",
                test=ev in TESTS, raw=m.group(0))


class Tones:
    """Two-tone detector: returns |mark| - |space| for every sample, scaled by the signal."""
    def __init__(self, mark, space, width):
        self.n = width
        self.f = (mark, space)
        self.i = 0
        self.tail = np.zeros(width - 1, np.float64)

    def feed(self, a):
        x = np.concatenate((self.tail, a))
        t = (np.arange(len(x)) + self.i) / AUDIO
        self.i = (self.i + len(a)) % AUDIO if all(float(f).is_integer() for f in self.f) else self.i + len(a)
        out = []
        for f in self.f:
            c = np.cumsum(np.concatenate(([0], x * np.exp(-2j * np.pi * f * t))))
            out.append(np.abs(c[self.n:] - c[:-self.n]))
        self.tail = x[-(self.n - 1):]
        return out


class Same:
    BIT = AUDIO / 520.8333333

    def __init__(self):
        self.tones = Tones(6250 / 3, 1562.5, 46)
        self.ph, self.prev, self.reg = 0.0, False, 0
        self.sync, self.nbits, self.chars = False, 0, []
        self.bursts = []
        self.t = 0.0
        self.last = ("", -1e9)

    def feed(self, a):
        """List of decoded warnings."""
        m, s = self.tones.feed(a)
        d = (m > s).tolist()
        out, step = [], 1 / self.BIT
        for v in d:
            if v != self.prev:
                self.prev = v
                self.ph -= 0.12 * (self.ph - 0.5)      # bit edges belong at phase 0.5, we sample at 1
            self.ph += step
            if self.ph >= 1:
                self.ph -= 1
                r = self._bit(v)
                if r:
                    out.append(r)
        self.t += len(a) / AUDIO
        return out

    def _bit(self, v):
        self.reg = (self.reg >> 1) | (0x8000 if v else 0)
        if not self.sync:
            if self.reg == 0xABAB:
                self.sync, self.nbits, self.chars = True, 0, []
            return None
        self.nbits += 1
        if self.nbits < 8:
            return None
        self.nbits = 0
        c = self.reg >> 8
        if c == 0xAB and not self.chars:
            return None
        if 32 <= c < 127 and len(self.chars) < 268:
            self.chars.append(chr(c))
            return None
        self.sync = False
        return self._burst("".join(self.chars))

    def _burst(self, text):
        if len(text) < 20:
            return None
        self.bursts = [(t, b) for t, b in self.bursts if self.t - t < 12] + [(self.t, text)]
        tries = [text]
        if len(self.bursts) >= 3:                     # best two out of three, letter by letter
            same = [b for _, b in self.bursts[-3:]]
            tries.append("".join(collections.Counter(c).most_common(1)[0][0] for c in zip(*same)))
        for t in tries:
            r = parse_same(t)
            if r and not (r["raw"] == self.last[0] and self.t - self.last[1] < 90):
                self.last = (r["raw"], self.t)
                return r
        return None


# -- ham text messages (APRS) -----------------------------------------------
def crc_x25(data):
    c = 0xFFFF
    for b in data:
        c ^= b
        for _ in range(8):
            c = (c >> 1) ^ 0x8408 if c & 1 else c >> 1
    return c ^ 0xFFFF


class _Hdlc:
    def __init__(self):
        self.ph, self.prev, self.lastbit = 0.0, False, False
        self.ones, self.bits, self.on = 0, [], False

    def run(self, levels, emit):
        step = 1200 / AUDIO
        for v in levels:
            if v != self.prev:
                self.prev = v
                self.ph -= 0.25 * (self.ph - 0.5)
            self.ph += step
            if self.ph >= 1:
                self.ph -= 1
                bit = v == self.lastbit               # NRZI: no change is a one
                self.lastbit = v
                if bit:
                    self.ones += 1
                    if self.on and self.ones <= 5:
                        self.bits.append(1)
                    if self.ones > 6:
                        self.on = False
                else:
                    if self.ones == 6:
                        if self.on:
                            self._frame(emit)
                        self.on, self.bits = True, []
                    elif self.ones < 5 and self.on:
                        self.bits.append(0)
                    self.ones = 0
                if len(self.bits) > 3000:
                    self.on, self.bits = False, []

    def _frame(self, emit):
        cut = self.bits[:-6]        # the closing flag's leading zero and its first five ones
        n = len(cut) // 8
        if n < 17 or len(cut) % 8:
            return
        f = bytes(sum(cut[i * 8 + k] << k for k in range(8)) for i in range(n))
        if crc_x25(f[:-2]) == f[-2] | f[-1] << 8:
            emit(f[:-2])


def ax25(frame):
    """Source, path and text of an APRS frame, or None."""
    calls, i = [], 0
    while i + 7 <= len(frame):
        a = frame[i:i + 7]
        name = "".join(chr(x >> 1) for x in a[:6]).strip()
        ssid = a[6] >> 1 & 15
        calls.append(name + (f"-{ssid}" if ssid else ""))
        i += 7
        if a[6] & 1:
            break
    if len(calls) < 2 or not all(re.fullmatch(r"[A-Z0-9-]{1,9}", c) for c in calls) or frame[i:i + 2] != b"\x03\xf0":
        return None
    return dict(src=calls[1], dest=calls[0], info=frame[i + 2:].decode("utf-8", "replace"))


def aprs_text(p):
    """Turns the packet into something a person can read. None when there is nothing to say."""
    t = p["info"].strip("\r\n\0 ")
    if t.startswith("}"):
        m = re.match(r"}([A-Z0-9-]+)>[^:]*:(.*)", t, re.S)
        return aprs_text(dict(src=m[1], info=m[2])) if m else None
    if not t:
        return None
    k, src = t[0], p["src"]
    if k == ":" and len(t) > 10 and t[10] == ":":
        to, msg = t[1:10].strip(), re.sub(r"\{\w*$", "", t[11:]).strip()
        if re.match(r"(ack|rej)\w", msg) or re.match(r"(PARM|UNIT|EQNS|BITS)\.", msg):
            return None
        if to.startswith("BLN"):
            return dict(src=src, kind="Bulletin", text=msg)
        return dict(src=src, kind=f"Message to {to}", text=msg)
    if k == ">":
        return dict(src=src, kind="Status", text=re.sub(r"^\d{6}z", "", t[1:]).strip())
    if k in "!=/@" or k == ";":
        body = t[1:]
        if k == ";":
            body = t[18:]
        if k in "/@":
            body = t[8:]
        m = re.match(r"(\d{4}\.\d\d[NS].\d{5}\.\d\d[EW])(.)(.*)", body, re.S)
        sym, rest = (m[2], m[3]) if m else ("", body[13:] if body[:1] in "/\\" else "")
        if sym == "_" or re.match(r"(\d{3}|\.{3})/(\d{3}|\.{3})g", rest):
            return dict(src=src, kind="Weather station", text=weather(rest) or "No readings")
        rest = re.sub(r"^\d{3}/\d{3}/?|/A=-?\d{5,6}|^PHG\d{4,5}/?", "", rest).strip()
        return dict(src=src, kind="Position", text=rest) if len(rest) > 3 else None
    return None


def weather(s):
    out = []
    if m := re.search(r"t(-?\d{2,3})", s):
        out.append(f"{(int(m[1]) - 32) * 5 / 9:.0f} °C")
    w = re.match(r"_?(\d{3})/(\d{3})", s)
    if w:
        d = ["north", "north-east", "east", "south-east", "south", "south-west", "west", "north-west"][round(int(w[1]) / 45) % 8]
        kmh = int(w[2]) * 1.609
        out.append("no wind" if kmh < 1 else f"wind {kmh:.0f} km/h from the {d}")
    if (m := re.search(r"g(\d{3})", s)) and int(m[1]):
        out.append(f"gusts {int(m[1]) * 1.609:.0f} km/h")
    if (m := re.search(r"h(\d\d)", s)):
        out.append(f"humidity {int(m[1]) or 100}%")
    return ", ".join(out)


class Aprs:
    def __init__(self):
        self.tones = Tones(1200.0, 2200.0, 20)
        self.decoders = [(g, _Hdlc()) for g in (0.6, 1.0, 1.8, 3.0)]   # radios differ in treble
        self.seen = {}

    def feed(self, a):
        m, s = self.tones.feed(a)
        frames, out = set(), []
        for g, h in self.decoders:
            h.run((m > s * g).tolist(), frames.add)
        now = time.time()
        self.seen = {k: t for k, t in self.seen.items() if now - t < 30}
        for f in frames:
            p = ax25(f)
            if p and (key := (p["src"], p["info"])) not in self.seen:
                self.seen[key] = now
                if r := aprs_text(p):
                    out.append(r)
        return out
