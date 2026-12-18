"""Notices when the internet drops, and starts timed recordings."""
import socket
import threading
import time

PROBES = [("1.1.1.1", 443), ("8.8.8.8", 443), ("9.9.9.9", 443)]
NEWS_SECONDS, OUTAGE_SECONDS = 600, 1800


def online():
    for addr in PROBES:
        try:
            socket.create_connection(addr, timeout=3).close()
            return True
        except OSError:
            continue
    return False


class Watch(threading.Thread):
    def __init__(self, radio, channels, store, probe=online):
        super().__init__(daemon=True)
        self.radio, self.channels, self.store, self.probe = radio, channels, store, probe
        self.internet, self.since = None, None      # True, False or None while unknown
        self.hour = None

    def news(self):
        return self.channels.news(self.store.settings["news_channel"])

    def run(self):
        threading.Thread(target=self._net, daemon=True).start()
        while True:
            self.tick(time.localtime())
            time.sleep(1)

    def tick(self, t):
        if self.store.settings["switches"]["hourly"] and t.tm_min == 59 and t.tm_sec >= 45:
            key = (t.tm_yday, t.tm_hour)
            if key != self.hour:
                self.hour = key
                if self.news():
                    self.radio.book(self.news(), 60 - t.tm_sec + NEWS_SECONDS, "hourly")

    def _net(self):
        fails = 0
        while True:
            if self.probe():
                fails = 0
                self.net_is(True)
            else:
                fails += 1
                if fails >= 3:
                    self.net_is(False)
            time.sleep(5 if fails else 20)

    def net_is(self, up):
        if up == self.internet:
            return
        was, self.internet, self.since = self.internet, up, time.time()
        if was is True and not up:
            self.store.event("net", "The internet went down")
            if self.store.settings["switches"]["outage"] and self.news():
                self.radio.book(self.news(), OUTAGE_SECONDS, "outage")
        elif was is False:
            self.store.event("net", "The internet is back")
