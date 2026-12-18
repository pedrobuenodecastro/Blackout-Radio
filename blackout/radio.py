"""One dongle and what it is doing: listening, scanning, or searching a band.

Nothing here is global: a second dongle is a second Radio object.
"""
import queue
import threading
import time

import numpy as np

from . import dsp
from .decoders import AlertTone, Aprs, Same
from .sdr import RadioError, RtlTcp

HALF = 1_030_000          # usable half-width of the 2.4 MHz window
HANG = 3.0                # wait this long for a reply before moving on
MAX_HOLD = 180            # longest stay on one channel while scanning
CHECK_EVERY = 300         # re-check news stations while scanning

SHORTWAVE = [(5.9, 6.2), (7.2, 7.45), (9.4, 9.9), (11.6, 12.1), (13.57, 13.87), (15.1, 15.8)]


class Radio(threading.Thread):
    def __init__(self, channels, store, recordings, index=0, port=12340, spawn=True):
        super().__init__(daemon=True)
        self.channels, self.store, self.rec = channels, store, recordings
        self.dev = RtlTcp(index, port, spawn)
        self.lock = threading.RLock()
        self.status, self.ok = "Starting the dongle", False
        self.mode, self.sel = "idle", None          # what the person chose
        self.scan_only = None
        self.booking = None                         # dict(channel, until, kind) from the scheduler
        self.jobs = []                              # one-off: check, fm, am, sw
        self.busy = ""
        self.signals, self.found = {}, {}
        self.snr = None
        self.hearing = None                         # channel and frequency heard while scanning
        self.skip = False
        self.locked = {}
        self.loops = 0.0
        self.listeners = []
        self.running = True
        self._gain = "unset"
        self._reset_tuner()

    # -- control, called from the web server ---------------------------------
    def listen(self, id):
        c = self.channels.get(id)
        if not c:
            raise KeyError(id)
        with self.lock:
            self._drop_booking()
            if c["kind"] == "voice":
                self.mode, self.sel, self.scan_only = "scan", c, c["id"]
            else:
                self.mode, self.sel, self.scan_only = "listen", c, None

    def scan(self, on):
        with self.lock:
            self._drop_booking()
            if on:
                self.mode, self.scan_only = "scan", None
            elif self.mode == "scan":
                c = self.channels.news(self.store.settings["news_channel"])
                self.mode, self.sel, self.scan_only = ("listen", c, None) if c else ("idle", None, None)

    def off(self):
        with self.lock:
            self._drop_booking()
            self.mode, self.sel, self.scan_only = "idle", None, None

    def job(self, name):
        with self.lock:
            if self.rec.active:
                raise ValueError("A recording is running. Stop it first, because searching interrupts it.")
            if name not in self.jobs:
                self.jobs.append(name)

    def book(self, channel, seconds, kind):
        """Timed recording. The person's own recording always wins."""
        with self.lock:
            if self.booking or (self.rec.manual_on and not (self.sel and self.sel["id"] == channel["id"])):
                return False
            self.booking = dict(channel=channel, until=time.time() + seconds, kind=kind, started=False)
            return True

    def _drop_booking(self):
        b, self.booking = self.booking, None
        if b:
            self.rec.finish(b["kind"])

    def cancel_booking(self, kind):
        with self.lock:
            if self.booking and self.booking["kind"] == kind:
                self._drop_booking()

    def subscribe(self):
        q = queue.Queue(maxsize=60)
        self.listeners = self.listeners + [q]
        return q

    def unsubscribe(self, q):
        self.listeners = [x for x in self.listeners if x is not q]

    # -- main loop -------------------------------------------------------------
    def run(self):
        while self.running:
            try:
                if not self.ok:
                    self.dev.open()
                    self._gain = "unset"
                    self._reset_tuner()
                    self.ok, self.status = True, "Connected"
                    if not self.signals:
                        self.jobs = ["check"]
                self._step()
            except RadioError as e:
                self.ok, self.status, self.snr, self.hearing, self.busy = False, str(e), None, None, ""
                self.rec.tuned(None)
                self.dev.close()
                for _ in range(30):
                    if self.running:
                        time.sleep(0.1)
        self.rec.tuned(None)
        self.dev.close()

    def stop(self):
        self.running = False
        self.join(8)

    def _step(self):
        g = self.store.settings["gain"]
        if g != self._gain:
            self.dev.set_gain(g)
            self._gain = g
        with self.lock:
            b = self.booking
            if b and time.time() > b["until"]:
                self._drop_booking()
                b = None
            mode, sel = ("listen", b["channel"]) if b else (self.mode, self.sel)
            job = self.jobs.pop(0) if self.jobs and not b else None
        if job:
            self.rec.tuned(None)
            self._reset_tuner()
            try:
                getattr(self, "_job_" + job)()
            finally:
                self.busy = ""
        elif mode == "listen" and sel:
            self._listen(sel, b)
        elif mode == "scan":
            self.rec.tuned(None)
            self._scan()
        else:
            self.rec.tuned(None)
            self._reset_tuner()
            self.snr = None
            if self.dev.center is None:
                self.dev.tune(101_400_000)
            self.dev.read()

    def _reset_tuner(self):
        self.cur, self.demod, self.hearing = None, None, None

    def _out(self, pcm):
        b = pcm.tobytes()
        for q in self.listeners:
            try:
                q.put_nowait(b)
            except queue.Full:
                try:
                    q.get_nowait()
                    q.put_nowait(b)
                except (queue.Empty, queue.Full):
                    pass

    # -- listening to one station ------------------------------------------------
    def _listen(self, c, booking):
        if self.cur != c["id"]:
            self._reset_tuner()
            f = c.get("best", c["freqs"][0]) * 1e6
            self.dev.tune(f + 300_000)
            self.demod = dsp.make_demod(c["mode"], -300_000)
            self.tone = AlertTone() if c["kind"] == "broadcast" else None
            self.same = Same() if c["kind"] == "weather" else None
            self.aprs = Aprs() if c["kind"] == "data" else None
            self.cur = c["id"]
            self.warm = 4
            self.rec.tuned(c)
        if booking and not booking["started"]:
            booking["started"] = True
            self.rec.begin(booking["kind"])
        x = self.dev.read()
        snr = dsp.snr_db(dsp.spectrum(x), -300_000, dsp.WIDTH[c["mode"]])
        self.snr = snr if self.snr is None else 0.8 * self.snr + 0.2 * snr
        self.signals[c["id"]] = round(self.snr, 1)
        a = self.demod(x)
        if self.warm:                                   # filters settling after a retune
            self.warm -= 1
            return
        if self.snr < 4 and c["mode"] == "wfm":
            a = a * 0.15                                # no station there: do not blast static
        pcm = dsp.to_pcm(a)
        self._out(pcm)
        self.rec.audio(pcm)
        if self.tone and self.tone.feed(a):
            e = self.store.event("alert", f"Emergency alert tone heard on {c['label']}",
                                 "The voice message follows the tone. Keep listening to this station.", channel=c["id"])
            self.rec.alert(c, e)
        if self.same:
            for w in self.same.feed(self.demod.raw):
                e = self.store.event("alert", f"US weather radio: {w['title'].lower()}",
                                     f"{w['where']}. Valid for {w['hours']}." + (" This is a test. No action needed." if w["test"] else ""),
                                     channel=c["id"], test=w["test"])
                if not w["test"]:
                    self.rec.alert(c, e)
        if self.aprs:
            for m in self.aprs.feed(self.demod.raw):
                self.store.event("message", m["src"], m["text"], about=m["kind"])

    # -- scanning ------------------------------------------------------------------
    def _windows(self):
        """Groups the channels to scan into as few radio windows as possible."""
        todo = sorted((round(f * 1e6), c["id"]) for c in self.channels.items
                      if c["kind"] == "voice" and (c["id"] == self.scan_only or (not self.scan_only and c["scan"]))
                      for f in c["freqs"])
        groups = []
        for f, id in todo:
            if groups and f - groups[-1][0][0] <= 2 * HALF - 30_000:
                groups[-1].append((f, id))
            else:
                groups.append([(f, id)])
        out = []
        for g in groups:
            mid = (g[0][0] + g[-1][0]) // 2
            room = HALF - (g[-1][0] - g[0][0]) // 2
            # the exact centre of the window is blind, so no channel may sit there
            c = next((mid + d for s in range(0, max(1, room), 5000) for d in (s, -s)
                      if min(abs(mid + d - f) for f, _ in g) >= 18_000), mid + 18_000)
            out.append((c, g))
        return out

    def _wants_scan(self, only):
        return (self.running and self.mode == "scan" and self.scan_only == only
                and not self.booking and not self.jobs)

    def _scan(self):
        only, started = self.scan_only, time.time()
        self._reset_tuner()
        windows = self._windows()
        if not windows:
            self.status = "No channels are ticked for scanning"
            self.dev.read()
            return
        self.status = "Connected"
        for center, group in windows:
            if not self._wants_scan(only):
                return
            self.dev.tune(center)
            x = self.dev.read()
            p = dsp.spectrum(x)
            floor, now, best = dsp.noise_floor(p), time.time(), None
            peaks = {}
            for f, id in group:
                s = dsp.snr_db(p, f - center, dsp.WIDTH[self.channels.get(id)["mode"]] if self.channels.get(id) else 5000, floor)
                peaks[id] = max(s, peaks.get(id, -99))
                if s > self.store.settings["sensitivity"] and self.locked.get(f, 0) < now and (not best or s > best[0]):
                    best = (s, f, id)
            self.signals.update({k: round(v, 1) for k, v in peaks.items()})
            if best and (c := self.channels.get(best[2])):
                self._hold(c, best[1], center, x, only)
        self.loops = time.time() - started if not self.hearing else self.loops
        if not only and time.time() - self.signals.get("_at", 0) > CHECK_EVERY:
            self._job_check(quiet=True)

    def _hold(self, c, f, center, x, only):
        """Stay on a channel while someone is talking."""
        demod, voice = dsp.make_demod(c["mode"], f - center), dsp.VoiceDetector()
        width, limit = dsp.WIDTH[c["mode"]], self.store.settings["sensitivity"] - 3
        start = last = time.time()
        self.skip = False
        self.hearing = dict(id=c["id"], name=c["name"], mhz=f / 1e6, label=channel_label(c, f))
        self.rec.clip_start(dict(c, name=self.hearing["label"]))
        why = 0
        try:
            while self._wants_scan(only):
                s = dsp.snr_db(dsp.spectrum(x), f - center, width)
                now = time.time()
                self.snr = s
                talking = s > limit
                if talking:
                    last = now
                a = demod(x) * (1.0 if talking else 0.0)
                pcm = dsp.to_pcm(a)
                self._out(pcm)
                if now - last < 0.6:                    # leave the silences out of the recording
                    self.rec.clip_audio(a, pcm)
                voice.feed(a)
                if self.skip:
                    why = 300                           # the person pressed Skip: five minutes off
                    break
                if now - last > (HANG if voice.seconds else 0.8):
                    break
                if now - start > 5 and voice.seconds < 1:
                    why = 120                           # a carrier, static or data, not a voice
                    break
                if now - start > MAX_HOLD:
                    why = 20
                    break
                x = self.dev.read()
        finally:
            self.rec.clip_end()
            if why:
                self.locked[f] = time.time() + why
            self.hearing, self.snr = None, None

    # -- one-off searches --------------------------------------------------------------
    def _measure(self, center, blocks=2):
        self.dev.tune(center)
        return np.mean([dsp.spectrum(self.dev.read()) for _ in range(blocks)], axis=0)

    def _job_check(self, quiet=False):
        """Which stations are on the air right now?"""
        if not quiet:
            self.busy = "Checking your stations"
        for c in list(self.channels.items):
            if not self.running or (quiet and c["kind"] not in ("broadcast", "weather")):
                continue
            best = -99.0
            todo = c["freqs"] if c["kind"] == "weather" else c["freqs"][::7] if c["id"] == "frs" else [c["freqs"][0], c["freqs"][-1]]
            for f in dict.fromkeys(todo):
                p = self._measure(f * 1e6 + 300_000, 1)
                s = dsp.snr_db(p, -300_000, dsp.WIDTH[c["mode"]])
                if s > best:
                    best = s
                    if c["kind"] == "weather":
                        c["best"] = f
            self.signals[c["id"]] = round(best, 1)
        self.signals["_at"] = time.time()

    def _job_fm(self):
        self.busy = "Searching the FM band"
        raster = [round(88.1 + 0.2 * i, 1) for i in range(100)]
        level, floors = {}, []
        for mid in np.arange(88.8, 108.2, 1.6):
            p = self._measure(mid * 1e6)
            floors.append(dsp.noise_floor(p))
            for f in raster:
                off = (f - mid) * 1e6
                if -820_000 <= off < 820_000:
                    c = dsp.NFFT // 2 + off / 500
                    level[f] = max(level.get(f, 0), p[int(c - 150):int(c + 150)].mean())
        floor = float(np.percentile(floors, 20))
        self._report("fm", "wfm", level, floor, 10, 0.2)

    def _job_am(self):
        self.busy = "Searching the AM band"
        p = self._measure(1_115_000, 4)
        self._report("am", "am", self._carriers(p, 1.115, 0.53, 1.70, 0.010), dsp.noise_floor(p), 15, 0.010)

    def _job_sw(self):
        self.busy = "Searching shortwave"
        level, floors = {}, []
        for lo, hi in SHORTWAVE:
            mid = (lo + hi) / 2 + 0.503
            p = self._measure(mid * 1e6, 4)
            floors.append(dsp.noise_floor(p))
            level.update(self._carriers(p, mid, lo, hi, 0.005))
        self._report("sw", "am", level, float(np.median(floors)), 18, 0.005)

    @staticmethod
    def _carriers(p, mid, lo, hi, step):
        out = {}
        for k in range(round(lo / step), round(hi / step) + 1):
            f = round(k * step, 4)
            c = int(round(dsp.NFFT // 2 + (f - mid) * 1e6 / 500))
            if 2 <= c < dsp.NFFT - 2:
                out[f] = p[c - 1:c + 2].max()
        return out

    def _report(self, name, mode, level, floor, limit, step):
        out = []
        for f, v in sorted(level.items()):
            s = 10 * np.log10(v / floor + 1e-12)
            near = [level.get(round(f + d, 4), 0) for d in (-step, step)]
            if s > limit and v >= max(near):
                known = next((c["name"] for c in self.channels.items if c["mode"] == mode and abs(c["freqs"][0] - f) < step / 2), "")
                out.append(dict(mhz=f, snr=round(float(s), 1), word=dsp.word(s), name=known, mode=mode))
        self.found[name] = dict(t=time.time(), items=out)

    def state(self):
        with self.lock:
            b = self.booking
            cur = b["channel"] if b else self.sel if self.mode == "listen" else None
            return dict(ok=self.ok, status=self.status, mode="listen" if b else self.mode, channel=cur and cur["id"],
                        scan_only=self.scan_only, hearing=self.hearing, busy=self.busy, snr=self.snr,
                        word=dsp.word(self.snr) if self.snr is not None else "", loop=round(self.loops, 1),
                        booking=b and dict(kind=b["kind"], until=b["until"]), checked=self.signals.get("_at"))


def channel_label(c, f):
    mhz = f / 1e6
    if c["id"] == "frs":
        n = c["freqs"].index(min(c["freqs"], key=lambda x: abs(x - mhz)))
        return f"Walkie-talkie channel {n + 1}"
    if c["id"] == "cb":
        return "CB channel 9" if abs(mhz - 27.065) < 0.004 else "CB channel 19"
    return c["name"]
