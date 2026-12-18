"""Everything the app saves: settings, recordings, alerts and messages."""
import json
import re
import shutil
import threading
import time
import wave
from pathlib import Path

from .dsp import AUDIO

DEFAULT_SETTINGS = {
    "switches": {"smart": False, "hourly": False, "outage": False, "voice": False, "text": False},
    "news_channel": "",
    "sensitivity": 12,            # dB above the noise before a channel counts as talking
    "summary_language": "English",
    "gain": None,                 # None is automatic, otherwise tenths of a dB
    "limit_gb": 10,
    "keywords": ["alerte", "urgence", "évacuation", "panne", "Interac", "Hydro-Québec", "eau potable",
                 "911", "cyberattaque", "emergency", "evacuation", "outage", "boil water", "cyberattack", "shelter"],
}
# deleted first when space runs out; recordings made by hand are never deleted automatically
EXPENDABLE = ["voice", "smart", "hourly", "outage", "alert"]
WHY = {"manual": "You pressed record", "voice": "Voices while scanning", "smart": "Smart recording",
       "hourly": "Hourly news", "outage": "Internet dropped", "alert": "Emergency alert"}


def write_json(path, data):
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
    tmp.replace(path)


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.rec = self.root / "recordings"
        self.rec.mkdir(parents=True, exist_ok=True)
        self.lock = threading.RLock()
        self.settings = json.loads(json.dumps(DEFAULT_SETTINGS))
        try:
            saved = json.loads((self.root / "settings.json").read_text("utf-8"))
            sw = {k: bool(v) for k, v in saved.pop("switches", {}).items() if k in self.settings["switches"]}
            self.settings.update({k: v for k, v in saved.items() if k in self.settings})
            self.settings["switches"].update(sw)
        except (OSError, ValueError, AttributeError):
            pass
        self.items = {}
        for p in self.rec.glob("*.json"):
            try:
                m = json.loads(p.read_text("utf-8"))
                if (self.rec / f"{m['id']}.wav").exists():
                    self.items[m["id"]] = m
            except (OSError, ValueError, KeyError):
                continue
        self._recover()
        self.events = []
        try:
            self.events = json.loads((self.root / "events.json").read_text("utf-8"))
        except (OSError, ValueError):
            pass

    def _recover(self):
        """A power cut can leave a recording open. Fix its length so it still plays."""
        for m in list(self.items.values()):
            if m.get("open"):
                p = self.path(m["id"])
                size = p.stat().st_size
                with open(p, "r+b") as f:
                    f.seek(4); f.write((size - 8).to_bytes(4, "little"))
                    f.seek(40); f.write((size - 44).to_bytes(4, "little"))
                m["open"] = False
                m["seconds"] = round((size - 44) / 2 / AUDIO, 1)
                self.save(m)

    def save_settings(self):
        with self.lock:
            write_json(self.root / "settings.json", self.settings)

    # -- recordings ---------------------------------------------------------
    def path(self, id):
        if not re.fullmatch(r"[0-9]{8}-[0-9]{6}-[a-z0-9]+", id):
            raise KeyError(id)
        return self.rec / f"{id}.wav"

    def save(self, m):
        with self.lock:
            if m["id"] in self.items:
                write_json(self.rec / f"{m['id']}.json", m)

    def start(self, kind, channel, reason=None, back=0.0):
        t = time.time() - back
        with self.lock:
            base = time.strftime("%Y%m%d-%H%M%S", time.localtime(t)) + f"-{kind}"
            id, n = base, 1
            while id in self.items:
                n += 1
                id = f"{base}{n}"
            m = dict(id=id, kind=kind, channel=channel["id"], name=channel["name"], label=channel["label"],
                     lang=channel["lang"], start=t, seconds=0, why=reason or WHY[kind], open=True,
                     transcript=None, summary=None, words=[], state="")
            self.items[id] = m
            w = Writer(self, m)
            self.save(m)
            return w

    def delete(self, id):
        with self.lock:
            p = self.path(id)
            self.items.pop(id, None)
            p.unlink(missing_ok=True)
            p.with_suffix(".json").unlink(missing_ok=True)

    def delete_everything(self):
        with self.lock:
            n = len(self.items)
            self.items.clear()
            for p in self.rec.iterdir():
                if p.suffix in (".wav", ".json", ".tmp"):
                    p.unlink(missing_ok=True)
            self.events = []
            (self.root / "events.json").unlink(missing_ok=True)
            return n

    def used(self):
        with self.lock:
            return sum(int(m["seconds"] * AUDIO * 2) + 44 for m in self.items.values())

    def free(self):
        return shutil.disk_usage(self.rec).free

    def tidy(self):
        """Keep under the limit. Returns False when there is no room left to record."""
        limit = self.settings["limit_gb"] * 1e9
        with self.lock:
            while self.used() > limit or self.free() < 1e9:
                old = sorted((m for m in self.items.values() if not m["open"] and m["kind"] in EXPENDABLE),
                             key=lambda m: (EXPENDABLE.index(m["kind"]), m["start"]))
                if not old:
                    return self.used() <= limit and self.free() > 2e8
                self.delete(old[0]["id"])
        return True

    # -- alerts and messages ------------------------------------------------
    def event(self, kind, title, body="", **extra):
        e = dict(id=f"{time.time():.3f}", t=time.time(), kind=kind, title=title, body=body, **extra)
        with self.lock:
            self.events = [x for x in self.events if x["kind"] != kind][:] + \
                          ([x for x in self.events if x["kind"] == kind] + [e])[-300:]
            self._save_events()
        return e

    def update_event(self, id, **kw):
        with self.lock:
            for e in self.events:
                if e["id"] == id:
                    e.update(kw)
                    self._save_events()

    def _save_events(self):
        write_json(self.root / "events.json", self.events)


class Writer:
    """One recording being made."""
    def __init__(self, store, meta):
        self.store, self.meta = store, meta
        self.w = wave.open(str(store.path(meta["id"])), "wb")
        self.w.setnchannels(1); self.w.setsampwidth(2); self.w.setframerate(AUDIO)
        self.w.writeframes(b"")
        self.n = 0
        self.mark = 0

    def write(self, pcm):
        self.w.writeframesraw(pcm)
        self.n += len(pcm) // 2
        if self.n - self.mark > AUDIO * 5:
            self.mark = self.n
            self.w._file.flush()
            self.meta["seconds"] = round(self.n / AUDIO, 1)
            self.store.save(self.meta)

    def close(self):
        try:
            self.w.close()
        except (OSError, ValueError):
            pass
        self.meta["seconds"] = round(self.n / AUDIO, 1)
        self.meta["open"] = False
        self.store.save(self.meta)
        return self.meta

    def discard(self):
        self.close()
        self.store.delete(self.meta["id"])
