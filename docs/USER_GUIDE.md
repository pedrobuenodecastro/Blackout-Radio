# Blackout Radio: user guide

Turns a Nooelec NESDR SMArt v5 into a source of news, alerts and messages when the internet is down but the power is on. It runs on your Mac. Any phone on your home Wi-Fi can open it.

## Install, once, while you have internet

1. Unzip the folder somewhere permanent, such as your home folder.
2. Open Terminal, type `cd ` with a space, drag the folder onto the window and press Return.
3. Run `bash install.sh`
4. Try it without the dongle: `bash start.sh --demo`
5. Press Control-C, plug in the dongle and antenna, then run `bash start.sh`
6. Add your local stations: put your `my-stations.json` next to `install.sh` and start the app again, or use **Find every FM station**. `my-stations.example.json` shows the format.
7. Open **Setup** and press **Download speech files** if it is shown. Wait until everything says Ready.
8. If macOS asks whether Python may accept incoming connections, allow it. Your phone needs this.

## Before you need it

- Open the phone address shown in Setup and add it to your Home Screen.
- Switch off the internet at your router, keep the Wi-Fi on, and check that a news station still plays on your phone.
- The Mac and the router stop in a power cut. Keep a battery AM/FM radio too.

## What records, and when

Nothing records until you switch it on.

| Switch | Records | Stops |
|---|---|---|
| Recording button | What you are hearing | When you press it again |
| Smart recording | Important news, chosen by the AI on your Mac, from about 90 seconds before it was noticed | About a minute after the subject changes, or after 20 minutes |
| Hourly news | Your news station, from 15 seconds before each hour | After 10 minutes |
| When the internet drops | Your news station | After 30 minutes |
| Voices while scanning | Each conversation | When the talking ends |

Smart recording follows fixed rules before it asks the AI: an alert tone or one of your words always records. If the AI refuses, fails or is unsure, the sound is kept.

Sound takes about 170 MB an hour. At 10 GB, the oldest automatic recordings are deleted to make room. Recordings made with the button are never deleted automatically.

**Delete everything**, on the Recordings screen, removes all recordings, transcripts, alerts and messages. Stations and settings stay.

## Good to know

- One dongle does one thing at a time. Searching, scanning and timed recordings take it away from the station you were hearing.
- If you are recording with the button, hourly and internet-drop recordings wait until next time.
- AM and shortwave need a long wire antenna. The small antenna in the box suits FM and higher.
- Anyone on your Wi-Fi can open the app. To allow only this Mac: `bash start.sh --local-only`
- A sound on an iPhone stops when the screen locks.
- Listening is for your own information. Privacy and radio laws limit what you may do with other people's private conversations.

## Files

`data/` holds your recordings and settings. `blackout/` is the app, `helper/` the Apple speech and AI part, `demo/` the simulated stations. Tests: `.venv/bin/python -m unittest discover tests`

A second dongle: `blackout/radio.py` is written as one object per dongle, so a second one can be added later without rewriting it. The screens handle one for now.

Fonts: Barlow, SIL Open Font License, in `blackout/web/fonts`.
