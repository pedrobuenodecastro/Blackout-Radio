"""Talks to the dongle through `rtl_tcp`, the small server that ships with librtlsdr.

Using rtl_tcp keeps USB handling in a separate process: if the dongle is unplugged
or the driver crashes, the app survives and reconnects. Each dongle gets its own
RtlTcp object (device index + port), so a second dongle only needs a second object.
"""
import collections
import os
import shutil
import socket
import struct
import subprocess
import threading
import time

import numpy as np

FS = 2_400_000                 # samples per second, fixed
BLOCK = FS // 20               # 50 ms of samples
BLOCK_BYTES = BLOCK * 2
SETTLE_BLOCKS = 3              # old samples still in flight after a retune
_LUT = ((np.arange(256, dtype=np.float32) - 127.5) / 127.5).astype(np.float32)


class RadioError(Exception):
    """Message is written for the person using the app."""


def find_rtl_tcp():
    for p in (shutil.which("rtl_tcp"), "/opt/homebrew/bin/rtl_tcp", "/usr/local/bin/rtl_tcp"):
        if p and os.path.exists(p):
            return p
    return None


class RtlTcp:
    def __init__(self, index=0, port=12340, spawn=True):
        self.index, self.port, self.spawn = index, port, spawn
        self.proc = self.sock = None
        self.center = None
        self.dropped = 0
        self._q = collections.deque()
        self._cv = threading.Condition()
        self._skip = 0
        self._dead = True
        self._direct = None
        self._log = collections.deque(maxlen=40)

    # -- connection ---------------------------------------------------------
    def open(self):
        self.close()
        if self.spawn and not self._already_running():
            exe = find_rtl_tcp()
            if not exe:
                raise RadioError("The radio driver is missing. Run install.sh again.")
            self._log.clear()
            self.proc = subprocess.Popen(
                [exe, "-a", "127.0.0.1", "-p", str(self.port), "-d", str(self.index), "-s", str(FS)],
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, errors="replace")
            threading.Thread(target=self._drain_log, args=(self.proc,), daemon=True).start()
        deadline = time.time() + 8
        while True:
            if self.proc and self.proc.poll() is not None:
                time.sleep(0.2)
                raise RadioError(self._explain())
            try:
                s = socket.create_connection(("127.0.0.1", self.port), timeout=2)
                break
            except OSError:
                if time.time() > deadline:
                    self.close()
                    raise RadioError("The radio driver did not answer. Unplug the dongle, plug it back in and wait.")
                time.sleep(0.2)
        s.settimeout(5)
        try:
            hdr = b""
            while len(hdr) < 12:
                part = s.recv(12 - len(hdr))
                if not part:
                    raise OSError("closed")
                hdr += part
            if hdr[:4] != b"RTL0":
                raise OSError("bad header")
        except OSError:
            s.close()
            msg = self._explain()
            self.close()
            raise RadioError(msg)
        self.sock = s
        self._dead = False
        self.center = self._direct = None
        self._cmd(0x02, FS)
        self.set_gain(None)
        threading.Thread(target=self._reader, args=(s,), daemon=True).start()

    def _already_running(self):
        """After a crash an old rtl_tcp can still hold the dongle. Use it instead of fighting it."""
        try:
            socket.create_connection(("127.0.0.1", self.port), timeout=0.5).close()
            time.sleep(0.5)
            return True
        except OSError:
            return False

    def _drain_log(self, proc):
        for line in proc.stdout:
            self._log.append(line.strip())

    def _explain(self):
        text = " ".join(self._log).lower()
        if "no supported devices" in text:
            return "No dongle found. Plug in the NESDR SMArt."
        if "usb_claim" in text or "busy" in text or "usb_open" in text:
            return "Another program is using the dongle. Close it and wait."
        return "The dongle did not start. Unplug it, plug it back in and wait."

    def close(self):
        self._dead = True
        if self.sock:
            try:
                self.sock.close()
            except OSError:
                pass
            self.sock = None
        if self.proc:
            self.proc.terminate()
            try:
                self.proc.wait(3)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait(3)
            self.proc = None
        with self._cv:
            self._q.clear()
            self._cv.notify_all()

    # -- commands -----------------------------------------------------------
    def _cmd(self, c, v):
        try:
            self.sock.sendall(struct.pack(">BI", c, v & 0xFFFFFFFF))
        except (OSError, AttributeError):
            self._dead = True
            raise RadioError("The dongle was disconnected. Plug it back in.")

    def set_gain(self, tenth_db):
        """None means automatic gain."""
        self._cmd(0x03, 0 if tenth_db is None else 1)
        if tenth_db is not None:
            self._cmd(0x04, int(tenth_db))

    def tune(self, hz):
        """Centre the 2.4 MHz window on hz. Returns True if the radio moved."""
        hz = int(hz)
        if hz == self.center:
            return False
        direct = 2 if hz < 25_000_000 else 0        # NESDR SMArt v5: HF arrives on the Q input
        if direct != self._direct:
            self._cmd(0x09, direct)
            self._cmd(0x08, 1 if direct else 0)
            self._direct = direct
        self._cmd(0x01, hz)
        self.center = hz
        with self._cv:
            self._q.clear()
            self._skip = SETTLE_BLOCKS
        return True

    # -- samples ------------------------------------------------------------
    def _reader(self, s):
        try:
            while not self._dead and s is self.sock:
                buf = bytearray(BLOCK_BYTES)
                view, got = memoryview(buf), 0
                while got < BLOCK_BYTES:
                    n = s.recv_into(view[got:])
                    if not n:
                        raise OSError("closed")
                    got += n
                with self._cv:
                    if self._skip:
                        self._skip -= 1
                        continue
                    if len(self._q) >= 40:
                        self._q.popleft()
                        self.dropped += 1
                    self._q.append(buf)
                    self._cv.notify()
        except OSError:
            pass
        if s is self.sock:
            self._dead = True
        with self._cv:
            self._cv.notify_all()

    def read(self):
        """Next 50 ms as complex64."""
        with self._cv:
            end = time.time() + 5
            while not self._q:
                if self._dead or time.time() > end:
                    self._dead = True
                    raise RadioError("The dongle stopped sending. Unplug it and plug it back in.")
                self._cv.wait(0.5)
            buf = self._q.popleft()
        return _LUT[np.frombuffer(buf, np.uint8)].view(np.complex64)
