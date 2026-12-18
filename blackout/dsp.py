"""Signal processing: filters, demodulators, signal strength and voice detection."""
import numpy as np
from scipy.signal import firwin, lfilter, lfilter_zi, upfirdn, butter

from .sdr import FS

AUDIO = 24_000          # audio sample rate everywhere in the app
MID = 240_000


class Mixer:
    """Moves a signal from `offset` Hz to zero, keeping phase between blocks."""
    def __init__(self, offset, fs=FS):
        self.w = -2 * np.pi * offset / fs
        self.phase = 0.0
        self.table = None

    def __call__(self, x):
        if self.table is None or len(self.table) != len(x):
            self.table = np.exp(1j * self.w * np.arange(len(x))).astype(np.complex64)
        y = x * self.table * np.complex64(np.exp(1j * self.phase))
        self.phase = (self.phase + self.w * len(x)) % (2 * np.pi)
        return y


class Decimate:
    """Low-pass FIR and keep every d-th sample, continuous across blocks."""
    def __init__(self, cutoff, fs, d, taps_per_phase=8, dtype=np.complex64):
        n = taps_per_phase * d + 1
        self.h = firwin(n, cutoff, fs=fs).astype(np.float32)
        self.d, self.m = d, taps_per_phase
        self.tail = np.zeros(n - 1, dtype)

    def __call__(self, x):
        buf = np.concatenate((self.tail, x))
        self.tail = buf[-len(self.tail):]
        return upfirdn(self.h, buf, 1, self.d)[self.m:self.m + len(x) // self.d]


class IIR:
    def __init__(self, b, a):
        self.b, self.a = b, a
        self.z = lfilter_zi(b, a) * 0

    def __call__(self, x):
        y, self.z = lfilter(self.b, self.a, x, zi=self.z)
        return y


class Discriminator:
    def __init__(self, fs, deviation):
        self.k = fs / (2 * np.pi * deviation)
        self.last = np.complex64(1)

    def __call__(self, x):
        prev = np.concatenate(([self.last], x[:-1]))
        self.last = x[-1]
        return np.angle(x * np.conj(prev)).astype(np.float32) * self.k


def deemphasis(tau, fs):
    a = np.exp(-1 / (tau * fs))
    return IIR(np.array([1 - a]), np.array([1, -a]))


class WFM:
    """Broadcast FM, mono."""
    def __init__(self, offset):
        self.mix, self.d1 = Mixer(offset), Decimate(95_000, FS, 10)
        self.disc = Discriminator(MID, 75_000)
        self.d2 = Decimate(11_000, MID, 10, 24, np.float32)
        self.de = deemphasis(75e-6, AUDIO)

    def __call__(self, x):
        a = self.d2(self.disc(self.d1(self.mix(x))))
        self.raw = a
        return self.de(a) * 0.9


class NFM:
    """Narrow FM. self.raw keeps the undoctored audio for the data decoders."""
    def __init__(self, offset, deviation=5000, half_width=8000):
        self.mix, self.d1 = Mixer(offset), Decimate(60_000, FS, 10)
        self.d2 = Decimate(half_width, MID, 10, 16)
        self.disc = Discriminator(AUDIO, deviation)
        self.hp = IIR(*butter(3, 270, "high", fs=AUDIO))
        self.lp = IIR(*butter(4, 3400, fs=AUDIO))
        self.de = deemphasis(200e-6, AUDIO)

    def __call__(self, x):
        self.raw = np.clip(self.disc(self.d2(self.d1(self.mix(x)))), -2, 2)
        return self.de(self.lp(self.hp(self.raw))) * 1.1


class AM:
    def __init__(self, offset, half_width=4500):
        self.mix, self.d1 = Mixer(offset), Decimate(60_000, FS, 10)
        self.d2 = Decimate(half_width, MID, 10, 20)
        self.dc = IIR(*butter(1, 60, "high", fs=AUDIO))
        self.lp = IIR(*butter(4, 4200, fs=AUDIO))
        self.level = None

    def __call__(self, x):
        env = np.abs(self.d2(self.d1(self.mix(x))))
        m = float(env.mean()) + 1e-9
        self.level = m if self.level is None else 0.9 * self.level + 0.1 * m
        self.raw = self.lp(self.dc(env / self.level))
        return np.clip(self.raw, -1.2, 1.2) * 0.7


def make_demod(mode, offset):
    if mode == "wfm":
        return WFM(offset)
    if mode == "nfm":
        return NFM(offset, 5000, 8000)
    if mode == "frs":
        return NFM(offset, 2500, 6000)
    return AM(offset)


WIDTH = {"wfm": 150_000, "nfm": 11_000, "frs": 9_000, "am": 5_000}

# -- signal strength --------------------------------------------------------
NFFT = 4800             # 500 Hz per bin
_WIN = np.hanning(NFFT).astype(np.float32)


def spectrum(x):
    """Average power per 500 Hz bin, lowest frequency first."""
    seg = x[:len(x) // NFFT * NFFT].reshape(-1, NFFT)
    p = np.abs(np.fft.fft((seg - seg.mean()) * _WIN, axis=1)) ** 2
    return np.fft.fftshift(p.mean(axis=0))


def noise_floor(p):
    k = int(NFFT * 0.04)
    return float(np.percentile(p[k:-k], 25)) + 1e-12


def snr_db(p, offset, width, floor=None):
    """Channel power above the noise floor, in dB."""
    c = NFFT // 2 + offset / 500
    half = max(1, width / 1000)
    lo, hi = int(round(c - half)), int(round(c + half)) + 1
    if lo < 0 or hi > NFFT:
        return 0.0
    band = p[lo:hi].mean()
    return float(10 * np.log10(band / (floor or noise_floor(p)) + 1e-12))


WORDS = ((6, "No signal"), (12, "Weak"), (20, "Fair"), (30, "Good"))


def word(snr):
    if snr is None:
        return "Not checked"
    for limit, w in WORDS:
        if snr < limit:
            return w
    return "Strong"


# -- voice detection --------------------------------------------------------
class VoiceDetector:
    """Says whether the last second sounds like speech.

    Speech keeps changing loudness and has uneven tone colour. Static is flat and
    steady, tones are a single line, data bursts are steady in loudness.
    """
    FRAME = AUDIO // 50

    def __init__(self):
        self.buf = np.zeros(0, np.float32)
        self.seconds = 0.0       # speech heard since reset
        self.now = False

    def feed(self, a):
        self.buf = np.concatenate((self.buf, a.astype(np.float32)))
        while len(self.buf) >= AUDIO:
            self.now = self.is_voice(self.buf[:AUDIO])
            if self.now:
                self.seconds += 0.5
            self.buf = self.buf[AUDIO // 2:]
        return self.now

    @classmethod
    def is_voice(cls, a):
        f = a[:len(a) // cls.FRAME * cls.FRAME].reshape(-1, cls.FRAME)
        p = np.abs(np.fft.rfft(f * np.hanning(cls.FRAME), axis=1)) ** 2 + 1e-12
        band = p[:, 6:68]                             # 300 to 3400 Hz
        e = 10 * np.log10(band.sum(axis=1))
        top, low = np.percentile(e, (95, 10))         # percentiles, so one click does not count
        if top < -25:
            return False
        loud = band[e > top - 12]
        peak = np.median(loud.max(axis=1) / loud.sum(axis=1))
        # static stays under 1 dB of change and 2.5 dB of range; even faint speech is well above
        return bool(e.std() > 1.35 and top - low > 4 and peak < 0.85)


def to_pcm(a):
    return (np.clip(a, -1, 1) * 32000).astype("<i2")
