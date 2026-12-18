"""The web page and its API. Standard library only."""
import ipaddress
import json
import queue
import re
import socket
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import unquote, urlparse

from . import __version__, dsp

WEB = Path(__file__).parent / "web"
TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".woff2": "font/woff2", ".png": "image/png", ".txt": "text/plain",
         ".webmanifest": "application/manifest+json"}


class App:
    """Everything the page can ask for."""
    def __init__(self, store, channels, radio, recordings, assistant, watch, demo=False, phone=None):
        self.store, self.channels, self.radio = store, channels, radio
        self.rec, self.ai, self.watch, self.demo = recordings, assistant, watch, demo
        self.phone = phone

    def state(self):
        from .channels import GROUPS
        r, s = self.radio.state(), self.store
        sig = self.radio.signals
        return dict(
            version=__version__, demo=self.demo, phone=self.phone, now=time.time(), radio=r, rec=self.rec.state(),
            groups=[dict(id=g, title=t) for g, t in GROUPS],
            channels=[dict(c, snr=sig.get(c["id"]), word=dsp.word(sig.get(c["id"]))) for c in self.channels.items],
            settings=s.settings, news=(self.channels.news(s.settings["news_channel"]) or {}).get("id"), internet=dict(up=self.watch.internet, since=self.watch.since),
            ai=dict(ready=self.ai.ready, problem=self.ai.problem(), doing=self.ai.doing, queue=len(self.ai.q)),
            alert=self.latest(),
            found=self.radio.found, count=len(s.items), used=s.used())

    def latest(self):
        """The newest alert. A real one from the last day outranks a newer test."""
        a = [e for e in self.store.events if e["kind"] == "alert"]
        real = [e for e in a if not e.get("test") and time.time() - e["t"] < 86400]
        return (real or a or [None])[-1]

    def recordings(self):
        with self.store.lock:
            items = sorted(self.store.items.values(), key=lambda m: -m["start"])
            return dict(items=json.loads(json.dumps(items)), used=self.store.used(), free=self.store.free())

    def post(self, path, d):
        r, rec, s = self.radio, self.rec, self.store
        if path == "listen":
            r.listen(d["id"])
        elif path == "off":
            r.off()
        elif path == "scan":
            r.scan(bool(d["on"]))
        elif path == "skip":
            r.skip = True
        elif path == "find":
            if d["band"] not in ("fm", "am", "sw", "check"):
                raise ValueError("Unknown band")
            r.job(d["band"])
        elif path == "record":
            if d["on"] and r.mode == "idle" and not r.booking:
                raise ValueError("Choose a station first, then record.")
            rec.set_manual(bool(d["on"]))
        elif path == "switch":
            if d["name"] not in s.settings["switches"]:
                raise ValueError("Unknown switch")
            rec.set_switch(d["name"], bool(d["on"]))
            if not d["on"]:
                r.cancel_booking(d["name"])
        elif path == "settings":
            self.settings(d)
        elif path == "channel/add":
            return dict(id=self.channels.add(d.get("name", ""), d.get("mhz", 0), d.get("mode", ""), d.get("lang", "fr"))["id"])
        elif path == "channel/remove":
            if r.sel and r.sel["id"] == d["id"]:
                r.off()
            self.channels.remove(d["id"])
        elif path == "channel/scan":
            c = self.channels.get(d["id"])
            if c and c["kind"] == "voice":
                c["scan"] = bool(d["on"])
                self.channels.save()
        elif path == "recording/delete":
            m = s.items.get(d["id"])
            if m and m["open"]:
                raise ValueError("This one is still recording. Stop it first.")
            s.delete(d["id"])
        elif path == "recording/text":
            m = s.items[d["id"]]
            if m["open"]:
                raise ValueError("This one is still recording. Stop it first.")
            if not self.ai.ready:
                raise ValueError(self.ai.problem())
            m["state"] = "waiting"
            self.ai.transcribe(m)
        elif path == "delete-everything":
            if d.get("confirm") is not True:
                raise ValueError("Not confirmed")
            with r.lock:
                r._drop_booking()
            return dict(deleted=rec.delete_everything())
        elif path == "ai/check":
            self.ai.check()
        elif path == "ai/download":
            self.ai.download()
        else:
            raise KeyError(path)
        return {}

    def settings(self, d):
        s = self.store.settings
        if d.get("news_channel"):
            c = self.channels.get(d["news_channel"])
            if not c or c["kind"] != "broadcast":
                raise ValueError("Choose a station that is always on the air.")
            s["news_channel"] = c["id"]
        if "sensitivity" in d:
            s["sensitivity"] = min(25, max(6, int(d["sensitivity"])))
        if "limit_gb" in d:
            s["limit_gb"] = min(500, max(1, float(d["limit_gb"])))
        if "gain" in d:
            s["gain"] = None if d["gain"] in (None, "", "auto") else min(496, max(0, int(d["gain"])))
        if d.get("summary_language") in ("English", "French", "Portuguese"):
            s["summary_language"] = d["summary_language"]
        if "keywords" in d:
            words = d["keywords"] if isinstance(d["keywords"], list) else str(d["keywords"]).split(",")
            s["keywords"] = list(dict.fromkeys(w.strip()[:40] for w in words if len(w.strip()) > 1))[:60]
        self.store.save_settings()


def allowed_host(host):
    """Only answer to this Mac's own names, so a web page elsewhere cannot reach the app."""
    name = re.sub(r":\d+$", "", host or "").strip("[]").lower()
    if name == "localhost" or name.endswith(".local") or name == socket.gethostname().lower():
        return True
    try:
        ipaddress.ip_address(name)
        return True
    except ValueError:
        return False


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"
        server_version = "BlackoutRadio"
        sys_version = ""
        timeout = 60

        def log_message(self, *a):
            pass

        def reply(self, code, body=b"", type="application/json", **headers):
            if not isinstance(body, bytes):
                body = json.dumps(body, ensure_ascii=False).encode()
            self.send_response(code)
            self.send_header("Content-Type", type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            for k, v in headers.items():
                self.send_header(k.replace("_", "-"), v)
            self.end_headers()
            if self.command != "HEAD":
                self.wfile.write(body)

        def do_HEAD(self):
            self.do_GET()

        def do_GET(self):
            if not allowed_host(self.headers.get("Host")):
                return self.reply(403, {"error": "Open the app by its own address."})
            path = unquote(urlparse(self.path).path)
            try:
                if path == "/api/state":
                    return self.reply(200, app.state())
                if path == "/api/recordings":
                    return self.reply(200, app.recordings())
                if path == "/api/events":
                    with app.store.lock:
                        return self.reply(200, list(reversed(app.store.events)))
                if path == "/api/audio":
                    return self.audio()
                if m := re.fullmatch(r"/recordings/([0-9a-z-]+)\.wav", path):
                    return self.wav(m[1])
                f = WEB / ("index.html" if path == "/" else path.lstrip("/"))
                if WEB in f.resolve().parents and f.is_file() and f.suffix in TYPES:
                    return self.reply(200, f.read_bytes(), TYPES[f.suffix],
                                      Content_Security_Policy="default-src 'self'; style-src 'self' 'unsafe-inline'; frame-ancestors 'none'")
                self.reply(404, {"error": "Not found"})
            except KeyError:
                self.reply(404, {"error": "Not found"})
            except (BrokenPipeError, ConnectionResetError, TimeoutError):
                self.close_connection = True

        def do_POST(self):
            n = int(self.headers.get("Content-Length") or 0)
            # the custom header cannot be sent by another web site without permission
            if not allowed_host(self.headers.get("Host")) or self.headers.get("X-Blackout") != "1" or n > 100_000:
                self.close_connection = True
                return self.reply(403, {"error": "Refused"})
            try:
                d = json.loads(self.rfile.read(n) or b"{}")
                self.reply(200, app.post(urlparse(self.path).path.removeprefix("/api/"), d))
            except (KeyError, TypeError):
                self.reply(404, {"error": "That item no longer exists."})
            except ValueError as e:
                self.reply(400, {"error": str(e) or "That value is not valid."})

        def audio(self):
            """Live sound: raw 16-bit mono at 24 kHz, for as long as the page listens."""
            q = app.radio.subscribe()
            self.close_connection = True
            self.send_response(200)
            self.send_header("Content-Type", "application/octet-stream")
            self.send_header("Cache-Control", "no-store")
            self.send_header("Connection", "close")
            self.end_headers()
            try:
                while True:
                    try:
                        self.wfile.write(q.get(timeout=2))
                    except queue.Empty:
                        self.wfile.write(b"\0\0" * 240)      # also notices when the page has gone
            finally:
                app.radio.unsubscribe(q)

        def wav(self, id):
            """Recordings, with byte ranges so Safari can play and seek."""
            p = app.store.path(id)
            if id not in app.store.items or not p.exists():
                raise KeyError(id)
            size = p.stat().st_size
            a, b, code = 0, size - 1, 200
            m = re.fullmatch(r"bytes=(\d*)-(\d*)", self.headers.get("Range") or "")
            if m and (m[1] or m[2]):
                a, b = (int(m[1]), min(int(m[2] or size - 1), size - 1)) if m[1] else (max(0, size - int(m[2])), size - 1)
                if a > b:
                    return self.reply(416, b"", Content_Range=f"bytes */{size}")
                code = 206
            self.send_response(code)
            self.send_header("Content-Type", "audio/wav")
            self.send_header("Accept-Ranges", "bytes")
            self.send_header("Content-Length", str(b - a + 1))
            if code == 206:
                self.send_header("Content-Range", f"bytes {a}-{b}/{size}")
            if "download" in (urlparse(self.path).query or ""):
                self.send_header("Content-Disposition", f'attachment; filename="{id}.wav"')
            self.end_headers()
            if self.command == "HEAD":
                return
            with open(p, "rb") as f:
                f.seek(a)
                left = b - a + 1
                while left > 0 and (part := f.read(min(65536, left))):
                    self.wfile.write(part)
                    left -= len(part)
    return Handler


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def handle_error(self, request, client_address):
        pass


def serve(app, port, local_only=False):
    return Server(("127.0.0.1" if local_only else "0.0.0.0", port), make_handler(app))
