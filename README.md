# Blackout Radio

![Blackout Radio: a USB radio dongle and your Mac keep the news, alerts and neighbours coming in when the internet goes down](docs/images/hero.png)

**When the internet goes down, a USB radio dongle becomes your news desk.**

Cell towers, payment terminals and streaming news all depend on the same networks. Broadcast radio doesn't. Blackout Radio turns an RTL-SDR dongle and a Mac into a listening post for a digital outage. It finds the stations still on the air, catches emergency alerts, scans walkie-talkie, CB and ham channels for people talking, and uses Apple's on-device AI to keep only the news that matters. It never needs the internet to do any of it.

Open it on your Mac, or on any phone connected to your home Wi-Fi.

<sub>Screenshots use the built-in demo stations. The station names, alerts and messages shown are simulated.</sub>

---

## Why

The Canadian Centre for Cyber Security now asks households to prepare for *digital* disruptions: no internet, no cell service, no card payments, even with the power still on. The usual advice is to own a battery radio, and you should. But a battery radio can't do these things:

- tell you which of a dozen stations are actually broadcasting right now,
- hear the neighbours on walkie-talkie channel 5 while you're listening to the news,
- record the 2 pm bulletin while you're out,
- or tell you what the emergency alert said after you missed it.

A software-defined radio can, if something is listening for you.

## What it does

### 📻 Finds what's on the air
Search the whole FM band, the AM band or shortwave in seconds. Each station gets a plain-language signal rating, and you can add any station it finds with one tap.

### 🚨 Catches alerts
- Listens for the **Canadian Alert Ready tone** on whatever station you're tuned to.
- Decodes **US NOAA weather radio warnings** (SAME) from transmitters near the border, showing the warning type, the counties and how long it lasts.
- Reads **ham radio APRS** text messages, bulletins and weather-station reports.

### 🔎 Scans for people talking
**Scan everything** cycles through walkie-talkie (FRS, 22 channels), CB and local ham repeaters. It stops when someone speaks and moves on when they finish. Voice detection ignores static, dead carriers and data bursts. You choose which channels to include, and can skip any that won't stop chattering.

### ⏺️ Records only when you say so
Nothing records until you switch it on. Then you choose the rules:

| Switch | What it keeps |
|---|---|
| Record button | Exactly what you're hearing |
| **Smart recording** | Only important news, chosen by the AI on your Mac, including the minute before it started |
| Hourly news | Ten minutes from your news station at the top of every hour |
| When the internet drops | Thirty minutes of news, started automatically |
| Voices while scanning | Each conversation, without the silence |

Storage manages itself: the oldest automatic recordings go first, and recordings you made by hand are never removed. **Delete everything** wipes all of it with one confirmation.

![Recordings, with alerts and your keywords grouped at the top](docs/images/recordings.png)

### 🧠 On-device AI that knows its limits
On macOS 26 or later, Apple's on-device speech recognition transcribes French and English, Canadian French included. Apple's on-device language model then decides what's important and summarises alerts into *what, where and what to do*. Nothing leaves your Mac.

The AI is never the last line of defence:
- An alert tone or one of **your own keywords** (*panne*, *évacuation*, *boil water*…) always triggers a recording.
- If the model refuses, fails or isn't sure, the audio is **kept**.
- Every summary sits next to its transcript and the original recording.

![An emergency alert with its AI summary, and ham radio text messages](docs/images/alerts.png)

### 📱 Works on your phone, with no internet
The Mac serves the app over your home network. Add it to your phone's Home Screen and it keeps working with the internet unplugged, as long as the router has power.

<p align="center"><img src="docs/images/phone.png" width="300" alt="The Listen screen on a phone"></p>

### ✅ Tells you if you're ready
The Setup screen checks the dongle, the FM reception, the speech files and the AI. Then it reminds you to test the whole thing offline **before** you need it.

![Setup: readiness checks and settings](docs/images/setup.png)

## Try it in two minutes, no radio needed

The demo plays simulated stations through the real radio pipeline: news, an emergency alert tone, a US weather test, ham text messages and voices on scanned channels. Every voice in it says it is a demonstration.

```bash
bash install.sh
bash start.sh --demo
```

## Use it for real

**You need:**
- A Mac. Smart recording and transcripts also need Apple silicon and macOS 26 or later, with Apple Intelligence turned on.
- An RTL-SDR dongle. It was built for the **Nooelec NESDR SMArt v5**, whose built-in direct sampling covers AM and shortwave too. Other RTL-SDR dongles should work for FM and above.
- An antenna. The telescopic one in the box is fine for FM and VHF. AM and shortwave need a long wire.

```bash
bash install.sh      # once, while you have internet
bash start.sh        # whenever you want it running
```

`install.sh` sets up the radio driver (librtlsdr through Homebrew), a private Python environment, and builds the small Swift helper for Apple's speech and AI frameworks. Then open **Setup**, download the speech files and work through the checklist.

The full walkthrough is in the **[user guide](docs/USER_GUIDE.md)**.

## Your stations

Out of the box it knows the sources that work almost anywhere in North America: all seven US weather radio channels, FRS walkie-talkies 1 to 22, CB channels 9 and 19, APRS on 144.390 MHz and the WWV time signal. For local news, press **Find every FM station** and tap the ones you want, or add one by frequency on the Setup screen.

To set up a whole region at once, such as your news stations and nearby ham repeaters, copy `my-stations.example.json` to `my-stations.json` and edit it. That file stays on your Mac: `.gitignore` keeps it out of the repository, so your location doesn't end up on GitHub.

## How it works

![How it works: antenna, radio engine, recording rules and on-device AI, shown on any browser on your home Wi-Fi](docs/images/how.png)

- **Pure Python plus NumPy and SciPy** for the signal processing. No GNU Radio, no compiled DSP.
- **The standard-library web server.** Live audio streams to the browser as raw PCM, played with the Web Audio API. No framework, no build step, no CDN, so it really works offline.
- **The dongle runs in its own process** through `rtl_tcp`. If it's unplugged or crashes, the app tells you and reconnects by itself. A recording interrupted by a power cut is repaired on the next start.
- **Ready for a second dongle.** Each dongle is one independent radio object, so one can stay on the news while another scans. The screens support one dongle for now.

### Tested

`tests/` runs the decoders against noisy signals and the whole app against the simulated dongle. It covers the AI refusing, deleting everything mid-recording, a power cut, an unplugged dongle and the web server's request checks. The US alert decoder was also checked against real NOAA broadcast recordings.

```bash
.venv/bin/python -m unittest discover tests
```

## Honest limits

- **One dongle hears one thing at a time.** While scanning, it can miss the start of a conversation, a short APRS packet or an alert tone on a station it isn't on. A second dongle, or a plain battery radio left on the news, covers that.
- **No power, no Mac, no app.** Keep a battery AM/FM radio. Put the Mac and router on a UPS if you want this through a blackout.
- **Receive only.** You can't call for help with it.
- **On FM, the alert tone tells you to listen; the app can't read the alert itself.** The AI summary comes from transcribing the voice message that follows the tone.
- **AI summaries can be wrong.** That's why the recording is always kept.
- **Early days.** Tested end to end with simulated signals. Reports from real antennas and other Macs are very welcome.

Listening is for your own information. Laws in Canada and elsewhere limit what you may do with private radio conversations you overhear. Police and emergency-service channels are left out on purpose.

## Contributing

Ideas that would help most:
- Example `my-stations.json` files for other regions
- Results from real-world reception, including the scan sensitivity that works with your antenna
- Screens for two dongles
- Linux support (everything except the Apple AI helper should already be close)

## License

MIT. See [LICENSE](LICENSE). The Barlow fonts in `blackout/web/fonts` are under the SIL Open Font License.

## Credits

- [rtl-sdr](https://osmocom.org/projects/rtl-sdr/wiki) for the dongle driver and `rtl_tcp`
- [sameold](https://github.com/cbs228/sameold) for the public NOAA SAME sample recordings used in testing
- The [Barlow](https://github.com/jpt/barlow) typeface, SIL Open Font License
- Apple's Speech and Foundation Models frameworks

Not affiliated with Nooelec, Apple or NOAA.
