"""Decides when to record. Nothing here records unless a switch or the button is on.

audio() is called by the radio for every 50 ms of sound; everything slow (speech to
text, the AI) runs in Assistant's own thread and answers through decision().
"""
import collections
import threading

import numpy as np

from .dsp import AUDIO, VoiceDetector

RING = 180            # seconds of sound kept in memory for Smart recording
CHUNK = 30            # seconds of sound per AI question
BEFORE = 60           # seconds kept from before the important part
MAX_SMART = 20 * 60


class Recordings:
    def __init__(self, store, assistant):
        self.store, self.ai = store, assistant
        assistant.recordings = self
        self.lock = threading.RLock()
        self.manual_on = False
        self.active = {}                # kind -> Writer
        self.channel = None
        self.ring = collections.deque()
        self.ring_n = 0
        self.pos = 0                    # samples since the channel was tuned
        self.epoch = 0                  # changes with the channel, so late AI answers are ignored
        self.chunk, self.chunk_n = [], 0
        self.misses = 0
        self.alert_event, self.alert_left = None, 0
        self.clip = None
        self.full = False

    @property
    def sw(self):
        return self.store.settings["switches"]

    # -- called by the radio -------------------------------------------------
    def tuned(self, channel):
        """A continuous source was chosen (or None when scanning or idle)."""
        with self.lock:
            if channel and self.channel and channel["id"] == self.channel["id"]:
                return
            self._end_clip()
            for kind in list(self.active):
                self._finish(kind)
            self._reset_memory()
            self.channel = channel
            if channel and self.manual_on:
                self._begin("manual")

    def _reset_memory(self):
        self.ring.clear()
        self.chunk = []
        self.ring_n = self.chunk_n = self.pos = self.misses = 0
        self.epoch += 1

    def audio(self, pcm):
        with self.lock:
            b = pcm.tobytes()
            for w in list(self.active.values()):
                w.write(b)
            if not self.channel:
                return
            self.pos += len(pcm)
            if "alert" in self.active:
                self.alert_left -= len(pcm)
                if self.alert_left <= 0:
                    self._finish("alert")
            if not self.sw["smart"] or self.channel["kind"] == "data":
                if self.ring:
                    self._reset_memory()
                if "smart" in self.active:
                    self._finish("smart")
                return
            self.ring.append(b)
            self.ring_n += len(pcm)
            while self.ring_n > RING * AUDIO:
                self.ring_n -= len(self.ring.popleft()) // 2
            if self.ai.ready:
                self.chunk.append(pcm)
                self.chunk_n += len(pcm)
                if self.chunk_n >= CHUNK * AUDIO:
                    self.ai.ask_chunk(self.epoch, self.pos, self.channel, np.concatenate(self.chunk))
                    self.chunk, self.chunk_n = [], 0
            w = self.active.get("smart")
            if w and w.n > MAX_SMART * AUDIO:
                self._finish("smart")

    # voice clips, while scanning
    def clip_start(self, channel):
        with self.lock:
            self._end_clip()
            kind = "manual" if self.manual_on else "voice" if self.sw["voice"] else "smart" if self.sw["smart"] else None
            if kind:
                self.clip = (channel, kind, [], VoiceDetector())

    def clip_audio(self, a, pcm):
        with self.lock:
            if self.clip:
                self.clip[2].append(pcm)
                self.clip[3].feed(a)

    def clip_end(self):
        with self.lock:
            self._end_clip()

    def _end_clip(self):
        clip, self.clip = self.clip, None
        if not clip:
            return
        channel, kind, parts, voice = clip
        if voice.seconds < 1 or not self._room():
            return
        back = sum(map(len, parts)) / AUDIO
        w = self.store.start(kind, channel, back=back)
        w.write(np.concatenate(parts).tobytes())
        m = w.close()
        if kind == "smart":
            self.ai.judge_clip(m)            # deleted again if it turns out to be chatter
        else:
            self._after(m)

    def alert(self, channel, event):
        """An alert tone or a coded warning was heard."""
        with self.lock:
            if not self.sw["smart"] or not self.channel or channel["id"] != self.channel["id"]:
                return
            self.alert_left = 150 * AUDIO
            if "alert" not in self.active:
                self.alert_event = event
                self._begin("alert", seconds_back=20)

    # -- switches ------------------------------------------------------------
    def set_manual(self, on):
        with self.lock:
            self.manual_on = bool(on)
            if not on:
                self._finish("manual")
            elif self.channel and "manual" not in self.active:
                self._begin("manual")

    def set_switch(self, name, on):
        with self.lock:
            self.sw[name] = bool(on)
            self.store.save_settings()
            if not on:
                for kind in {"smart": ["smart", "alert"], "hourly": ["hourly"], "outage": ["outage"]}.get(name, []):
                    self._finish(kind)
                if name == "smart":
                    self._reset_memory()

    def delete_everything(self):
        with self.lock:
            self.manual_on = False
            self.clip = None
            for kind in list(self.active):
                self.active.pop(kind).close()
            self.alert_event = None
            self._reset_memory()
            self.ai.forget()
            return self.store.delete_everything()

    # -- starting and stopping -----------------------------------------------
    def _room(self):
        self.full = not self.store.tidy()
        return not self.full

    def _begin(self, kind, seconds_back=0, reason=None):
        if kind in self.active or not self.channel or not self._room():
            return
        old, n = [], 0
        for b in reversed(self.ring):
            if n >= seconds_back * AUDIO:
                break
            old.append(b)
            n += len(b) // 2
        w = self.store.start(kind, self.channel, reason, back=n / AUDIO)
        for b in reversed(old):
            w.write(b)
        self.active[kind] = w

    def begin(self, kind):
        with self.lock:
            self._begin(kind)

    def finish(self, kind):
        with self.lock:
            self._finish(kind)

    def _finish(self, kind):
        w = self.active.pop(kind, None)
        if not w:
            return
        if w.n < AUDIO:
            w.discard()
            return
        m = w.close()
        if kind == "alert":
            self.ai.explain_alert(m, self.alert_event)
            self.alert_event = None
        else:
            self._after(m)

    def _after(self, m):
        if self.sw["text"] or m["kind"] == "smart":
            self.ai.transcribe(m)

    # -- answer from the AI about a 30 s chunk --------------------------------
    def decision(self, epoch, end, keep, why):
        with self.lock:
            if epoch != self.epoch or not self.sw["smart"]:
                return
            w = self.active.get("smart")
            if keep:
                self.misses = 0
                if not w:
                    late = (self.pos - end) / AUDIO
                    self._begin("smart", CHUNK + BEFORE + late, f"Smart recording: {why}")
            elif w:
                self.misses += 1
                if self.misses >= 2:
                    self._finish("smart")
                    self.misses = 0

    def state(self):
        with self.lock:
            return dict(manual=self.manual_on, active=[dict(kind=k, seconds=round(w.n / AUDIO), id=w.meta["id"])
                                                      for k, w in self.active.items()], full=self.full)
