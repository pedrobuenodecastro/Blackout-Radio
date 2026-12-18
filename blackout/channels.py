"""Sources the app knows about.

Three layers:
  DEFAULTS            work anywhere in North America, shipped with the code
  my-stations.json    your local stations, next to install.sh; private, never pushed to git
  data/channels.json  what you add or change in the app
"""
import json
import re

FRS = [462.5625 + 0.025 * n for n in range(7)] + [467.5625 + 0.025 * n for n in range(7)] + \
      [462.55 + 0.025 * n for n in range(8)]

GROUPS = [("news", "Local news (FM)"), ("far", "Weather, and distant stations"),
          ("people", "Neighbours and volunteers"), ("mine", "Added by you")]


def ch(id, group, name, about, mhz, mode, kind, lang="fr", label=None, scan=False):
    f = [round(x, 5) for x in (mhz if isinstance(mhz, list) else [mhz])]
    return dict(id=id, group=group, name=name, about=about, freqs=f, mode=mode, kind=kind,
                lang=lang, label=label or fmt(f[0]), scan=scan)


def fmt(mhz):
    if mhz < 1.8:
        return f"{mhz * 1000:.0f}"
    return f"{mhz:.1f}" if 88 <= mhz <= 108 else f"{mhz:.3f}"


# kind: broadcast (always talking), weather (always talking, coded warnings), voice (silent until someone talks), data
NOAA = [162.400, 162.425, 162.450, 162.475, 162.500, 162.525, 162.550]
DEFAULTS = [
    ch("noaa", "far", "US weather radio (NOAA)", "Forecasts and warnings, if a US transmitter is in range", NOAA, "nfm", "weather", "en", label="WX"),
    ch("wwv", "far", "Time signal WWV, Colorado", "Exact time, shortwave. Needs a long antenna", 10.000, "am", "broadcast", "en"),
    ch("frs", "people", "Walkie-talkies, channels 1 to 22", "People nearby with ordinary handheld radios", FRS, "frs", "voice", label="FRS", scan=True),
    ch("cb", "people", "CB channels 9 and 19", "Emergency calls and truck drivers", [27.065, 27.185], "am", "voice", label="CB", scan=True),
    ch("aprs", "people", "Ham text messages (APRS)", "Short texts, shown under Alerts and messages", 144.390, "nfm", "data"),
]


def load_local(path):
    """Stations from a my-stations.json file: a list of {id, group, name, about, mhz, mode, kind, lang, scan}."""
    out = []
    try:
        for d in json.loads(path.read_text("utf-8")):
            out.append(ch(str(d["id"]), d.get("group", "news"), d["name"], d.get("about", ""), d["mhz"], d["mode"],
                          d.get("kind", "broadcast"), d.get("lang", "fr"), d.get("label"), bool(d.get("scan", False))))
    except FileNotFoundError:
        pass
    except (OSError, ValueError, KeyError, TypeError) as e:
        print(f"Could not read {path.name}: {e}", flush=True)
    return out


class Channels:
    def __init__(self, path, local=None):
        self.path = path
        own = load_local(local) if local else []
        self.items = [c for c in own if c["group"] == "news"] + [dict(c) for c in DEFAULTS] + [c for c in own if c["group"] != "news"]
        self.builtin = {c["id"] for c in self.items}
        try:
            saved = json.loads(path.read_text("utf-8"))
            for c in self.items:
                if c["id"] in saved.get("scan", {}):
                    c["scan"] = bool(saved["scan"][c["id"]])
            mine = saved.get("mine", [])
            self.items = [c for c in mine if c["group"] == "news"] + self.items + [c for c in mine if c["group"] != "news"]
        except (OSError, ValueError, AttributeError):
            pass

    def save(self):
        data = {"scan": {c["id"]: c["scan"] for c in self.items},
                "mine": [c for c in self.items if c["id"] not in self.builtin]}
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=1), "utf-8")
        tmp.replace(self.path)

    def news(self, id=None):
        """The chosen news station, else the first station that is always on the air."""
        c = self.get(id) if id else None
        if c and c["kind"] == "broadcast":
            return c
        return next((c for c in self.items if c["kind"] == "broadcast" and c["mode"] == "wfm"), None)

    def get(self, id):
        return next((c for c in self.items if c["id"] == id), None)

    def add(self, name, mhz, mode="", lang="fr"):
        name = re.sub(r"\s+", " ", str(name)).strip()[:60]
        mhz = float(mhz)
        if not name:
            raise ValueError("Give the station a name.")
        if not 0.15 <= mhz <= 1750:
            raise ValueError("The NESDR SMArt covers 0.15 to 1750 MHz.")
        if mode not in ("wfm", "nfm", "frs", "am"):
            mode = "wfm" if 87.5 <= mhz <= 108 else "am" if mhz < 30 or 118 <= mhz < 137 else "nfm"
        talks = mode == "wfm" or (mode == "am" and mhz < 26)
        id = "my-" + re.sub(r"[^0-9]", "-", f"{mhz:.4f}")
        if self.get(id):
            raise ValueError("That frequency is already in your list.")
        c = ch(id, "news" if mode == "wfm" else "mine", name, "Added by you", mhz, mode, "broadcast" if talks else "voice",
               "en" if lang == "en" else "fr", scan=not talks)
        self.items.append(c)
        self.save()
        return c

    def remove(self, id):
        if id.startswith("my-"):
            self.items = [c for c in self.items if c["id"] != id]
            self.save()
