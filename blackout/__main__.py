import argparse
import os
import signal
import socket
import subprocess
import sys
import webbrowser
from pathlib import Path

from .assistant import Assistant
from .channels import Channels
from .radio import Radio
from .recording import Recordings
from .server import App, serve
from .store import Store
from .watch import Watch

ROOT = Path(__file__).resolve().parent.parent


def lan_address():
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        s.connect(("192.0.2.1", 9))          # sends nothing, only asks which address would be used
        return s.getsockname()[0]
    except OSError:
        return None
    finally:
        s.close()


def main():
    p = argparse.ArgumentParser(prog="blackout", description="Blackout Radio")
    p.add_argument("--port", type=int, default=8090)
    p.add_argument("--demo", action="store_true", help="use simulated stations instead of the dongle")
    p.add_argument("--local-only", action="store_true", help="do not let phones on the home Wi-Fi connect")
    p.add_argument("--device", type=int, default=0, help="which dongle, if several are plugged in")
    p.add_argument("--data", type=Path, help="where to save recordings and settings")
    p.add_argument("--no-browser", action="store_true")
    a = p.parse_args()

    data = a.data or ROOT / ("data-demo" if a.demo else "data")
    sim = None
    rtl_port = 12340 + a.device
    if a.demo:
        rtl_port = 12440
        sim = subprocess.Popen([sys.executable, str(ROOT / "demo" / "fake_dongle.py"), str(rtl_port)])
    helper = os.environ.get("BLACKOUT_HELPER", "").split() or \
        ([str(ROOT / "helper" / "blackout-ai")] if (ROOT / "helper" / "blackout-ai").exists() else None)

    store = Store(data)
    channels = Channels(Path(data) / "channels.json", ROOT / ("demo/stations.json" if a.demo else "my-stations.json"))
    ai = Assistant(store, helper)
    rec = Recordings(store, ai)
    radio = Radio(channels, store, rec, a.device, rtl_port, spawn=not a.demo)
    watch = Watch(radio, channels, store)
    ip = None if a.local_only else lan_address()
    phone = f"http://{ip}:{a.port}" if ip else None
    try:
        web = serve(App(store, channels, radio, rec, ai, watch, a.demo, phone), a.port, a.local_only)
    except OSError:
        if sim:
            sim.terminate()
        sys.exit(f"Port {a.port} is in use. Is Blackout Radio already running? Open http://localhost:{a.port}")
    def quit(*_):
        raise KeyboardInterrupt
    for sig in (signal.SIGTERM, signal.SIGHUP):      # also when the Terminal window is closed
        signal.signal(sig, quit)
    for t in (ai, radio, watch):
        t.start()
    print(f"\nBlackout Radio is running.\n\n  On this Mac:    http://localhost:{a.port}", flush=True)
    if phone:
        print(f"  On your phone:  {phone}   (same Wi-Fi)", flush=True)
    print("\nKeep this window open. Press Control-C to stop.\n", flush=True)
    if not a.no_browser:
        webbrowser.open(f"http://localhost:{a.port}")
    try:
        web.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        for sig in (signal.SIGTERM, signal.SIGHUP, signal.SIGINT):
            signal.signal(sig, signal.SIG_IGN)
        radio.stop()
        if ai.helper:
            ai.helper.close()
        if sim:
            sim.terminate()
            sim.wait(5)


main()
