"""Run with:  python3 -m unittest discover tests     (about two minutes, no dongle needed)"""
import http.client, json, os, signal, subprocess, sys, tempfile, time, unittest
from pathlib import Path
import numpy as np

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "demo")]
import signals as S
from blackout import dsp
from blackout.assistant import fields, find_words
from blackout.decoders import AlertTone, Aprs, Same
from blackout.watch import Watch


def feed(d, a, n=1200):
    out = []
    for i in range(0, len(a) - n, n):
        r = d.feed(a[i:i + n])
        out += r if isinstance(r, list) else [r] if r else []
    return out


class Decoders(unittest.TestCase):
    rng = np.random.default_rng(1)

    def test_same(self):
        a = S.same("ZCZC-WXR-SVR-050019-033007+0130-3511705-KBTV/NWS-")
        r = feed(Same(), a + self.rng.normal(0, .4, len(a)))
        self.assertEqual([(x["title"], x["test"]) for x in r], [("Severe thunderstorm warning", False)])
        self.assertIn("Orleans VT", r[0]["where"])

    def test_alert_tone(self):
        a = S.alert_tone()
        self.assertEqual(len(feed(AlertTone(), a + self.rng.normal(0, .1, len(a)))), 1)
        self.assertEqual(feed(AlertTone(), self.rng.normal(0, .3, 24000 * 20)), [])

    def test_aprs(self):
        a = np.concatenate([np.concatenate((np.zeros(4000), S.aprs("N0CALL-9", f":BLN1     :Test {i}"))) for i in range(10)] + [np.zeros(4000)])
        self.assertGreaterEqual(len(feed(Aprs(), a + self.rng.normal(0, .1, len(a)))), 9)

    def test_static_is_not_voice(self):
        self.assertFalse(any(dsp.VoiceDetector.is_voice(self.rng.normal(0, .3, 24000)) for _ in range(60)))


class Words(unittest.TestCase):
    def test_keywords(self):
        self.assertEqual(find_words("Une évacuation, le 911", ["evacuation", "911", "eau"]), ["evacuation", "911"])
        self.assertEqual(find_words("un beau bateau", ["eau"]), [])

    def test_answers(self):
        self.assertEqual(fields("**IMPORTANT:** yes\nSUMMARY: Water is unsafe.")["SUMMARY"], "Water is unsafe.")
        self.assertEqual(fields("I'm sorry, I can't help."), {})


class Schedule(unittest.TestCase):
    def test_hour_and_outage(self):
        calls = []
        class R:
            def book(self, c, s, k): calls.append((c["id"], k)); return True
        class St:
            settings = {"switches": {"hourly": True, "outage": True}, "news_channel": "x"}
            def event(self, *a): pass
        class C:
            def news(self, i): return {"id": i}
        w = Watch(R(), C(), St())
        for s in (44, 45, 46, 59):
            w.tick(time.struct_time((2026, 12, 17, 13, 59, s, 3, 351, 0)))
        self.assertEqual(calls, [("x", "hourly")])
        w.net_is(False)                       # offline since start: nothing dropped
        w.net_is(True); w.net_is(False)
        self.assertEqual(calls[1:], [("x", "outage")])


class Stations(unittest.TestCase):
    def test_private_list_and_news_choice(self):
        from blackout.channels import Channels
        d = Path(tempfile.mkdtemp())
        self.assertIsNone(Channels(d / "c.json").news(""))                 # nothing local: no news station yet
        c = Channels(d / "c.json", ROOT / "my-stations.example.json")
        self.assertEqual(c.news("")["id"], "news-fr")
        self.assertEqual(c.news("news-en")["id"], "news-en")
        self.assertEqual(c.items[0]["group"], "news")
        added = c.add("FM 95.5", "95.5", "wfm")
        again = Channels(d / "c.json", ROOT / "my-stations.example.json")
        self.assertEqual([x["id"] for x in again.items if x["id"].startswith("my-")], [added["id"]])
        self.assertNotIn("news-fr", json.loads((d / "c.json").read_text())["mine"])


class Live(unittest.TestCase):
    PORT = 8197

    def start(self, mode="normal", data=None):
        self.dir = data or tempfile.mkdtemp()
        env = dict(os.environ, BLACKOUT_HELPER=f"{sys.executable} {ROOT}/tests/fake_helper.py {mode}")
        self.p = subprocess.Popen([sys.executable, "-m", "blackout", "--demo", "--no-browser", "--port", str(self.PORT), "--data", self.dir],
                                  cwd=ROOT, env=env, stdout=subprocess.DEVNULL, start_new_session=True)
        self.addCleanup(self.stop)
        self.until(lambda: self.get("state")["radio"]["checked"] and self.get("state")["ai"]["ready"], 25)

    def stop(self, sig=signal.SIGTERM):
        try:
            if sig == signal.SIGKILL:
                os.killpg(self.p.pid, sig)
            else:
                self.p.send_signal(sig)
        except ProcessLookupError:
            pass
        self.p.wait()
        time.sleep(.5)

    def call(self, path, data=None, headers=None, host=None, method=None):
        c = http.client.HTTPConnection("127.0.0.1", self.PORT, timeout=10)
        h = {"X-Blackout": "1", "Host": host or "localhost"} if headers is None else headers
        c.request(method or ("GET" if data is None else "POST"), path, None if data is None else json.dumps(data), h)
        r = c.getresponse()
        body = r.read()
        c.close()
        return r.status, body, r

    def get(self, p): return json.loads(self.call("/api/" + p)[1])
    def post(self, p, **d): s, b, _ = self.call("/api/" + p, d); return s, json.loads(b)

    def until(self, f, sec):
        end = time.time() + sec
        while time.time() < end:
            try:
                if v := f():
                    return v
            except (OSError, ValueError):
                pass
            time.sleep(.3)
        self.fail("timed out")

    def items(self): return self.get("recordings")["items"]

    def test_chatter_is_not_kept(self):
        self.start("plain")
        self.post("switch", name="smart", on=True)
        self.post("listen", id="demo-en")
        time.sleep(38)
        self.assertEqual(self.items(), [])
        self.assertEqual(self.get("state")["rec"]["active"], [])

    def test_refusal_is_kept_then_delete_everything(self):
        self.start("refuse")
        self.post("switch", name="smart", on=True)
        self.post("listen", id="demo-en")
        self.until(lambda: self.items(), 45)
        self.assertIn("not sure", self.items()[0]["why"])
        self.post("record", on=True)
        time.sleep(2)
        self.assertEqual(self.post("delete-everything")[0], 400)
        s, r = self.post("delete-everything", confirm=True)
        self.assertEqual((s, r["deleted"]), (200, 2))
        self.assertEqual(self.items(), [])
        self.assertFalse(self.get("state")["rec"]["manual"])
        self.assertEqual(list(Path(self.dir, "recordings").iterdir()), [])
        time.sleep(3)
        self.assertEqual(list(Path(self.dir, "recordings").iterdir()), [])

    def test_power_cut_and_web_rules(self):
        self.start()
        self.assertEqual(self.post("record", on=True)[0], 400)
        self.post("listen", id="demo-en")
        self.until(lambda: self.get("state")["radio"]["snr"], 5)
        self.post("record", on=True)
        time.sleep(13)
        self.stop(signal.SIGKILL)
        self.start(data=self.dir)
        m = self.items()[0]
        self.assertFalse(m["open"]); self.assertGreater(m["seconds"], 8)
        wav = f"/recordings/{m['id']}.wav"
        s, b, r = self.call(wav, headers={"Host": "localhost", "Range": "bytes=0-99"})
        self.assertEqual((s, len(b)), (206, 100)); self.assertEqual(b[:4], b"RIFF")
        size = int(r.getheader("Content-Range").split("/")[1])
        self.assertEqual(int.from_bytes(b[40:44], "little"), size - 44)
        self.assertEqual(self.call("/api/off", {}, headers={"Host": "localhost"})[0], 403)       # no custom header
        self.assertEqual(self.call("/api/state", host="evil.example")[0], 403)
        self.assertEqual(self.call("/../store.py")[0], 404)
        self.assertEqual(self.call("/recordings/..%2f..%2fsettings.wav")[0], 404)
        self.assertEqual(self.post("recording/delete", id="../x")[0], 404)
        self.assertEqual(self.post("channel/add", name="<b>x</b>", mhz="5000")[0], 400)
        self.assertEqual(self.post("channel/add", name="Test", mhz="95.5")[0], 200)
        self.assertEqual(self.post("recording/delete", id=m["id"])[0], 200)
        self.assertEqual(self.items(), [])

    def test_closing_the_window_stops_everything(self):
        self.start()
        self.p.send_signal(signal.SIGHUP)
        self.p.wait(15)
        self.until(lambda: subprocess.run(["pgrep", "-g", str(self.p.pid)], stdout=subprocess.DEVNULL).returncode == 1, 3)

    def test_unplug(self):
        self.start()
        self.post("listen", id="demo-en")
        self.post("switch", name="hourly", on=False)
        sim = int(subprocess.check_output(["pgrep", "-g", str(self.p.pid), "-f", "fake_dongle"]).split()[0])
        self.post("record", on=True); time.sleep(3)
        os.kill(sim, signal.SIGKILL)
        self.until(lambda: not self.get("state")["radio"]["ok"], 8)
        self.assertFalse(self.items()[0]["open"])
        sim2 = subprocess.Popen([sys.executable, str(ROOT / "demo/fake_dongle.py"), "12440"])
        self.addCleanup(sim2.kill)
        self.until(lambda: self.get("state")["radio"]["ok"], 20)
        # recording continues in a new file once the dongle is back
        self.until(lambda: len(self.items()) == 2 and self.items()[0]["seconds"] > 0 or self.get("state")["rec"]["active"], 10)


if __name__ == "__main__":
    unittest.main()
